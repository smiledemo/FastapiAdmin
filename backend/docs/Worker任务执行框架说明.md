# Worker 任务执行框架说明文档

## 一、背景与架构总览

FastapiAdmin 的"长时任务"（知识库摄入/解析/索引、知识图谱构建、数据集生成、RAG 评测等）由一套**持久化任务框架**驱动。它不把任务状态放在 Redis 队列里（Redis 队列宕机即丢失），而是把任务意图持久化到 PostgreSQL 的 `task_records` 表，Redis/ARQ 仅作为**投递信封**——即使 Redis 全部丢失，任务仍能从 DB 重新发布。

### 1.1 三层架构

```
┌─────────────────────────────────────────────────────────────┐
│ API 层：Tasker.enqueue / create_in_session                   │  发起任务
│   ↓ create TaskRecord(pending) + dedupe_key                  │  去重
│   ↓ publish_task → arq.enqueue_job("process_task", task_id)  │  投递信封
├─────────────────────────────────────────────────────────────┤
│ 执行层：process_task(ctx, task_id)                           │  ARQ 任务函数
│   ↓ claim (advisory lock + 容量闸)                            │  认领 lease
│   ↓ TaskContext + handler 协程 + heartbeat 协程               │  执行 + 续租
│   ↓ finish_owned / release_interrupted_owner                 │  收尾
├─────────────────────────────────────────────────────────────┤
│ 领域层：TaskDefinition.load_handler()                        │  按 type 惰性加载
│   例 run_knowledge_graph → build_pending_chunks 五阶段流水线  │  实际业务
└─────────────────────────────────────────────────────────────┘
```

- **发布层**（`task_service.py` 的 `Tasker`、`task_queue_service.py`）：创建 TaskRecord、去重、`enqueue_job` 投递。
- **执行层**（`task_service.py` 的 `process_task`）：认领 lease、加载 handler、启动心跳、超时/取消/中断收尾。
- **领域层**（`knowledge_task_service.py` 等）：具体业务逻辑，由 `task_registry.py` 的注册表按 `task_type` 映射。

### 1.2 关键现状声明（务必先读）

本仓库实现了 worker 的**全部业务逻辑库**（任务函数、发布、claim/lease/心跳/对账、五阶段流水线），但**缺少三处接线**，导致 worker 进程当前无法在仓库内直接启动：

| 缺口                                       | 说明                                                                                                                    | 影响                                                        |
| ------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------- |
| **ARQ `WorkerSettings` 进程入口**          | 无 `WorkerSettings` 类、无 `functions=[process_task]` 映射、`main.py` 无 worker 子命令（仅 `run`/`revision`/`upgrade`） | `arq worker` 进程无法启动，`enqueue_job` 投递的消息无人消费 |
| **`reconcile_and_publish_tasks` 周期调度** | 函数已实现（`task_queue_service.py:41`），但全仓库无任何调用点，未接入 APScheduler 或 asyncio 循环                      | lease 过期任务不会被自动收敛，pending 任务不会被自动重发    |
| **ARQ pool 生命周期接入**                  | `close_queue_clients()`（`run_queue_service.py:249`）已定义但 `lifespan`（`init_app.py:65-80`）关闭段未调用             | pool 不随应用关闭释放                                       |

下文第二到七章详述**已实现**的各层逻辑（含并发设计）；第八章给出完整生命周期示例；第九章给出**接线示例**（如何补齐缺口让 worker 跑起来）。注意第九章的代码是文档示例，并非仓库现有源码。

### 1.3 核心技术栈

框架由以下技术组合实现，每一项承担明确职责：

| 技术                             | 角色           | 在框架中的体现                                                                                                                                                                    |
| -------------------------------- | -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **ARQ**                          | 异步任务队列库 | 任务投递信封。`enqueue_job("process_task", task_id)` 把消息写入 Redis 队列，worker 进程按 `WorkerSettings.functions` 拉取消费（`arq_queue_redis.py`、`task_queue_service.py:17`） |
| **Redis**                        | 消息中间件     | 仅承载 ARQ 队列消息，不存任务状态。通过 `ArqRedis` pool 连接，连接配置复用 `RedisSettings`（`arq_queue_redis.py:22`）                                                             |
| **PostgreSQL**                   | 任务状态中枢   | 所有任务意图持久化在 `task_records` 表。Redis 全丢失也能从 DB 重发——这是"持久化"的核心（`model/models_business.py`）                                                              |
| **SQLAlchemy 2.0 (async)**       | 异步 ORM       | 所有 CRUD 经 `async_db_session` 异步执行，如 `claim`/`renew_lease`/`reconcile_expired_leases`（`task_curd.py`）                                                                   |
| **PostgreSQL advisory lock**     | 并发容量闸     | `pg_advisory_xact_lock(hashtext("durable-task-capacity"))` 串行化"running 计数"，保证全局并发上限（`task_curd.py:202`）                                                           |
| **FOR UPDATE SKIP LOCKED**       | 并发安全行锁   | 对账收敛与向量记录认领时，多实例并发不抢同一行（`task_curd.py:393`）                                                                                                              |
| **数据库时钟 clock_timestamp()** | lease 判定基准 | `check_control` 用 `func.clock_timestamp()` 而非 Python `datetime.now()`，避免各 worker 机器时钟偏差导致 lease 误判（`task_curd.py:232`）                                         |
| **asyncio**                      | 并发协调       | handler、heartbeat、三个领域 worker 都是 asyncio 协程；用 `Queue`（背压）、`Event`（唤醒/结束信号）、`Semaphore`（Neo4j 并发限 8）、`to_thread`（同步 Neo4j 驱动卸载到线程）      |
| **Typer**                        | CLI 入口       | `main.py` 的命令框架，当前只有 `run`/`revision`/`upgrade`（worker 命令待补）                                                                                                      |
| **FastAPI lifespan**             | 应用生命周期   | `init_app.py` 的 `lifespan` 管理 DB/APScheduler/Redis/限流器初始化与关闭                                                                                                          |
| **APScheduler**                  | 定时调度器     | 已在 lifespan 启动，可用于接线对账周期任务（`ap_scheduler.py`）                                                                                                                   |

**核心设计思想**是"PG 存意图 + Redis 作信封"的混合架构。这与纯 ARQ/Celery（状态全在 Redis/RabbitMQ）不同：任务状态、lease、心跳、进度全部落在 PostgreSQL，Redis 只负责把"该执行哪个 task_id"这个信号投递给 worker。即使 Redis 宕机，任务也不会丢失——`publish_pending_tasks` 能从 DB 重新投递所有 pending 任务。lease/心跳机制借鉴分布式租约模型：worker 用 `worker_id:uuid` 作为每次 attempt 的唯一身份，获得 30s 租约、每 10s 续租；租约过期后失去写入权，由对账协程收敛为 failed。这套机制不依赖 ARQ 自身的可见性超时，完全由 PG 事务保证正确性。

并发控制是该框架的一个重点，单独在第七章详述。

### 1.4 自研逻辑与框架依赖边界

理解这套 worker 的关键是分清"哪些是借框架现成能力、哪些是纯代码自研"。下表把本文档各章涉及的全部技术按此二分归类。

**依赖框架/库的部分（外围基础设施）**

这些是第三方或标准库提供的现成能力，框架只调用、不重写：

| 依赖                       | 性质             | 承担职责                                                                   | 自研是否触碰其内部                                         |
| -------------------------- | ---------------- | -------------------------------------------------------------------------- | ---------------------------------------------------------- |
| **ARQ**                    | 第三方任务队列库 | 任务投递信封：`enqueue_job` 写消息、worker 拉 `process_task` 消费          | 否，仅作投递通道；且消费端（`WorkerSettings`）本仓库未接线 |
| **redis-py / ArqRedis**    | 第三方客户端     | Redis 消息中间件连接，publisher pool                                       | 否，用 `create_pool` 建连接                                |
| **SQLAlchemy 2.0 (async)** | 第三方 ORM       | PG 异步 ORM，`async_db_session`                                            | 否，工具库                                                 |
| **asyncio**                | Python 标准库    | 协程调度、`Queue`/`Event`/`Semaphore`/`to_thread`/`shield`/`wait`/`gather` | 否，标准库原语                                             |
| **neo4j python driver**    | 第三方客户端     | Neo4j 同步驱动，经 `to_thread` 卸载                                        | 否，只调 `tx.run`                                          |
| **pymilvus**               | 第三方客户端     | Milvus 向量库连接/写入/删除                                                | 否，只调 `upsert`/`delete`                                 |
| **FastAPI lifespan**       | 第三方框架       | Web 应用生命周期容器（容纳初始化/关闭）                                    | 否，worker 不跑在其中                                      |
| **Typer**                  | 第三方 CLI       | `main.py` 命令入口                                                         | 否，worker 命令待补                                        |
| **APScheduler**            | 第三方调度器     | 定时作业（可选接线对账周期任务）                                           | 否，仅作周期触发源                                         |
| **PostgreSQL**             | 数据库引擎       | 任务状态中枢、advisory lock、SKIP LOCKED、clock_timestamp                  | 否，用其原生能力                                           |

**纯代码自研的部分（核心可靠性逻辑）**

这些决定 worker 可靠性的逻辑全部基于 PG 原生能力 + asyncio 标准库手写，不依赖任何任务/调度框架，替换 ARQ 也不用改一行：

| 机制                     | 实现方式                                                     | 文档位置 | 所属章节     |
| ------------------------ | ------------------------------------------------------------ | -------- | ------------ |
| **lease 租约**           | `lease_expires_at` 字段 + `clock_timestamp()` 判断           | 4.2      | 第四章       |
| **心跳续租**             | `_heartbeat_task` 协程每 10s `renew_lease`                   | 4.1      | 第四章       |
| **全局容量闸**           | `pg_advisory_xact_lock` + count(running) ≤ 4                 | 7.2      | 第七章       |
| **投递幂等**             | CAS `WHERE status='pending'` 拒绝重复认领                    | 7.3      | 第七章       |
| **对账收敛**             | `reconcile_expired_leases` + `FOR UPDATE SKIP LOCKED`        | 5.2      | 第五章       |
| **优雅关闭收敛**         | `release_interrupted_owner` + `_clear_execution`             | 5.1      | 第五章       |
| **任务去重**             | `dedupe_key` = sha256(type + payload)                        | 2.3      | 第二章       |
| **断点续建**             | chunk 状态字段（extraction_result / graph_indexed）三分支    | —        | 知识图谱文档 |
| **领域五阶段流水线**     | `Queue`/`Event`/`Semaphore`/`to_thread` 协程编排             | 7.4-7.5  | 第七章       |
| **哨兵关闭与异常收敛**   | N 个 None 哨兵 + `gather(return_exceptions=True)`            | 7.6      | 第七章       |
| **向量认领租约**         | SKIP LOCKED + lock_token + 300s lease                        | 7.8      | 第七章       |
| **槽位即时重发**         | finally 里 `_publish_pending_after_slot_release`             | 7.10     | 第七章       |
| **进度上报**             | `set_progress` + `report_progress`（5s 周期）                | —        | 知识图谱文档 |
| **任务注册表**           | `TaskDefinition` + `import_module` 惰性加载 handler          | 3.3      | 第三章       |
| **Neo4j MERGE 幂等模板** | `graph_utils` 手写 Cypher MERGE 语句                         | —        | 知识图谱文档 |
| **数据归一化**           | `normalize_extraction_result` 去重合并实体对象               | —        | 知识图谱文档 |
| **稳定 ID 计算**         | `compute_entity_id`/`compute_triple_id` = hashstr(kb_id:...) | —        | 知识图谱文档 |
| **PG upsert 策略**       | `on_conflict_do_update` / `on_conflict_do_nothing`           | —        | 知识图谱文档 |

**设计理由**

这套"框架投递 + 纯代码自研"的分工是有意为之，核心动机是**状态放 PG 而非 Redis**：

1. **可靠性逻辑自研而非借 ARQ 现成**。ARQ/Celery 的任务状态（可见性超时、重试计数）存在 Redis，Redis 宕机即丢失。本框架要的是任务不因中间件宕机而丢失，故把 lease、心跳、对账、容量闸、去重全部落在 PG 事务里，用 advisory lock、SKIP LOCKED、clock_timestamp 这些 PG 原生能力保证正确性。

2. **ARQ 降级为纯投递通道**。ARQ 只承担"把 task_id 这个信号从 Redis 取出来交给 `process_task`"的职责。即便完全替换掉 ARQ（例如改成直接轮询 PG 的 pending 任务），上表"纯代码自研"一栏的逻辑一行都不用改——这正是 ARQ 消费端未接线、框架仍能讨论自研逻辑的原因。

3. **领域流水线不用任务编排框架**。`build_pending_chunks` 五阶段并发用 asyncio 标准库原语手写，而非 Celery chain/group 或 ARQ 的任务链。因为流水线在单进程单事务内运行，跨进程编排框架反而增加复杂度与不可控性。

简言之：**框架管投递与客户端连接，自研管状态、可靠性与业务流水线**。两者边界清晰，自研部分是这套 worker 真正的价值所在。

## 二、任务发布层

### 2.1 Tasker 发起任务

`Tasker`（`task_service.py:146`）是发起任务的门面。两种主要入口：

```python
# 方式一：直接 enqueue（最常用）
task = await tasker.enqueue(
    name="知识图谱构建",
    task_type="knowledge_graph_index",
    payload={"kb_id": kb_id, "mode": "all_vectors"},
)
# 内部：create TaskRecord(pending) + 若创建成功则 _publish_created_task

# 方式二：会话内创建（跨表事务一致性）
async with async_db_session() as session:
    task = await tasker.create_in_session(session, name=..., task_type=..., payload=...)
    # 此时不发布，需显式：
await tasker.publish(task)
```

`enqueue`（`task_service.py:153`）→ `_enqueue_task`（`task_service.py:295`）→ `create_or_get_in_session`（`task_curd.py:103`）创建记录，成功后 `_publish_created_task`（`task_service.py:288`）调 `publish_task`。发布失败只记日志不回滚——任务留在 `pending`，由对账重发兜底：

```python
logger.warning("Task publication failed; pending intent will be retried")
```

实际 API 调用示例（`knowledge_base/controller.py`）：

```python
task = await tasker.enqueue(
    name=f"知识图谱构建-{kb.name}",
    task_type="knowledge_graph_index",
    payload={"kb_id": kb_id, "mode": mode},
)
```

### 2.2 publish_task 投递信封

`publish_task`（`task_queue_service.py:17`）是投递的唯一入口：

```python
async def publish_task(task_id: str) -> None:
    pool = await get_arq_pool()                       # 惰性创建 ArqRedis pool
    await pool.enqueue_job("process_task", task_id)   # 任务名以字符串投递
```

`get_arq_pool`（`run_queue_service.py:88`）是模块级单例 `_arq_pool`，首次调用时 `create_arq_redis_pool()`。ARQ 的 `enqueue_job` 把消息写入 Redis 队列，等待 worker 进程拉取。

> 注意：`enqueue_job` 的第一个参数 `"process_task"` 是字符串任务名。ARQ worker 进程需要通过 `WorkerSettings.functions` 把这个字符串解析回 `process_task` 函数对象——这正是缺口之一（见第九章）。

### 2.3 去重机制（dedupe_key）

`Tasker._dedupe_key`（`task_service.py:363`）用 `sha256(task_type + json(payload_match))` 生成指纹：

```python
@staticmethod
def _dedupe_key(task_type: str, payload_match: dict[str, Any]) -> str:
    serialized = json.dumps(payload_match, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{task_type}:{serialized}".encode()).hexdigest()
```

通过 `enqueue_unique_by_payload`（`task_service.py:170`）传入 `payload_match={"kb_id": kb_id}`：同一知识库的图谱构建任务在未达终态前不会被重复创建。任务进入终态（success/failed/cancelled）时 `_clear_execution(clear_dedupe=True)`（`task_curd.py:484`）清空 `dedupe_key`，允许重新发起。

### 2.4 publish_pending_tasks 批量重发

`publish_pending_tasks`（`task_queue_service.py:52`）从 DB 取 pending 任务批量重投：

```python
async def publish_pending_tasks(*, limit: int = 200) -> list[str]:
    repository = TaskCRUD()
    for record in await repository.list_pending(limit=limit):   # 按 created_at asc
        get_task_definition(record.type)                         # 校验类型已注册
        if record.cancel_requested:                              # pending 但已请求取消
            await repository.request_cancel(record.id, ...); continue
        get_task_definition(record.type, handler_version)        # 校验版本
        await publish_task(record.id)                            # 投递
```

重复投递的 ARQ 消息由执行层的 `claim` 拒绝（见 3.2），保证幂等。

## 三、任务认领与执行层（process_task）

`process_task`（`task_service.py:427`）是 ARQ 任务函数，签名为 `(ctx: dict, task_id: str)`，符合 ARQ 约定。它编排单个任务从认领到收尾的完整生命周期。

### 3.1 前置校验

```python
record = await repo.get(task_id)
if record is None or record.status in TERMINAL_STATUSES:
    return                                   # 不存在或已终态，直接返回
definition = get_task_definition(record.type, handler_version)
if record.cancel_requested:
    await repo.request_cancel(record.id, ...); return
```

### 3.2 认领 lease（claim）

每次执行生成唯一 owner，用 advisory lock 做全局容量闸：

```python
process_identity = str(ctx.get("worker_id") or "task-worker")
owner = f"{process_identity}:{uuid.uuid4().hex}"          # 每次 attempt 唯一
record, claimed = await repo.claim(
    task_id, worker_id=owner,
    lease_seconds=TASK_LEASE_SECONDS,                     # =30s
    max_running=DURABLE_TASK_MAX_RUNNING,                 # =4
)
if not claimed or record is None:
    return                                                 # 已被认领或容量满，留 pending 等重发
```

`claim`（`task_curd.py:183`）的关键逻辑：

```python
# 用 PostgreSQL advisory lock 串行化"容量计数"，避免并发误判
await session.execute(select(func.pg_advisory_xact_lock(func.hashtext("durable-task-capacity"))))
running_count = ... SELECT count(*) WHERE status='running'
if running_count >= max_running:
    return None, False                                     # 容量满，不认领（任务留 pending）
# 仅当 status='pending' 且 owner 匹配时，CAS 置 running
UPDATE task_records SET status='running', worker_id=..., lease_expires_at=now+30s WHERE id=... AND status='pending'
```

容量闸（`DURABLE_TASK_MAX_RUNNING=4`）保证全局最多 4 个任务同时 running。这是**任务执行层**的并发限制，不是 ARQ worker 进程的 `max_jobs`。

### 3.3 启动 handler 与心跳

```python
context = TaskContext(task_id, owner, record.payload or {})
handler = definition.load_handler()                       # 惰性 import_module(module).function
execution = asyncio.create_task(handler(context), name=f"durable-task:{task_id}")
heartbeat = asyncio.create_task(_heartbeat_task(context, execution), ...)
```

`TaskDefinition.load_handler`（`task_registry.py:27`）惰性加载：`getattr(import_module(self.module), self.function)`。例如 `knowledge_graph_index` → `app.ai_services.knowledge_task_service:run_knowledge_graph`。

### 3.4 等待、超时与收尾

```python
done, pending = await asyncio.wait({execution}, timeout=timeout_seconds)
if not done:                                              # 超时
    context._request_cancel("timeout")
    await repo._finish_task_failure(status="failed", message="任务执行超时", ...)
else:
    result = execution.result()
    await repo.finish_owned(status="success", result=result,
                           before_finish=success_handler, before_cancel=failure_handler)
```

`timeout_seconds` 来自 `TASKER_DEFAULT_TIMEOUT_SECONDS`（`task_service.py:26`，默认 `6*60*60`=6 小时，可由环境变量覆盖）。

### 3.5 取消与中断收尾

```python
except asyncio.CancelledError:
    if context.cancellation_reason == "cancelled":        # 用户主动取消
        await repo.finish_owned(status="cancelled", before_cancel=failure_handler)
    elif context.cancellation_reason == "lease_lost":     # lease 已被对账收走
        pass                                              # 静默退出，无权写
    else:                                                 # worker 优雅关闭等
        await repo.release_interrupted_owner(
            task_id, worker_id=owner,
            error="worker_shutdown: worker 停止时任务中断",
            before_fail=failure_handler,
        )
except Exception as exc:                                  # 业务异常
    await repo._finish_task_failure(status="failed", error=str(exc), ...)
finally:
    heartbeat.cancel()
    await asyncio.gather(execution, heartbeat, return_exceptions=True)
    await repo._publish_pending_after_slot_release()      # 释放槽后立即重发 pending
```

`finally` 里的 `_publish_pending_after_slot_release`（`task_curd.py`）是关键设计：任务无论成功失败，释放 running 槽位后立即重发 pending 任务，让空闲容量被迅速填满——不依赖对账协程的 30s 周期。

## 四、心跳与 lease 续租机制

### 4.1 心跳协程 _heartbeat_task

`_heartbeat_task`（`task_service.py:369`）与 handler 协程并行运行：

```python
async def _heartbeat_task(context: TaskContext, execution: asyncio.Task) -> None:
    repo = TaskCRUD()
    while not execution.done():
        await asyncio.sleep(TASK_HEARTBEAT_SECONDS)       # =10s
        if execution.done():
            return
        renewed, cancel_requested = await repo.renew_lease(
            context.task_id, worker_id=context.worker_id,
            lease_seconds=TASK_LEASE_SECONDS,              # =30s
        )
        if not renewed:                                   # lease 已丢（被对账收走或过期）
            context._request_cancel("lease_lost"); execution.cancel(); return
        if cancel_requested:                              # 用户请求取消
            context._request_cancel("cancelled"); execution.cancel(); return
```

### 4.2 renew_lease（CRUD 层）

`renew_lease`（`task_curd.py:262`）：

```python
record = await self._lock_task(session, task_id)          # SELECT ... FOR UPDATE
if not self._is_live_owner(record, worker_id, now):       # status=running + worker_id 匹配 + lease 未过期
    return False, ...                                      # 不是合法 owner，拒绝续租
UPDATE task_records SET heartbeat_at=now, lease_expires_at=now+30s WHERE id=...
return True, record.cancel_requested
```

**只有未过期的合法 owner 能续租**。一旦 lease 过期，owner 失去写入权，必须由对账处置。

### 4.3 数值关系

| 参数                                        | 值  | 来源                       |
| ------------------------------------------- | --- | -------------------------- |
| 心跳间隔 `TASK_HEARTBEAT_SECONDS`           | 10s | `task_queue_service.py:11` |
| lease 时长 `TASK_LEASE_SECONDS`             | 30s | `task_queue_service.py:10` |
| 对账周期 `TASK_RECONCILIATION_SECONDS`      | 30s | `task_queue_service.py:12` |
| 单任务超时 `TASKER_DEFAULT_TIMEOUT_SECONDS` | 6h  | `task_service.py:26`       |
| 最大并发 `DURABLE_TASK_MAX_RUNNING`         | 4   | `task_service.py:27`       |

心跳 10s + lease 30s ⇒ 正常情况 lease 永不过期（每 10s 续到 +30s）。worker 崩溃后心跳停止，lease 在 ≤30s 后过期，再经 ≤30s 对账周期被收敛——**最坏约 60s 内中断任务被标记 failed**。

### 4.4 热路径检查点 raise_if_cancelled

`TaskContext.raise_if_cancelled`（`task_service.py:111`）是只读检查，可在业务热路径频繁调用：

```python
async def raise_if_cancelled(self) -> None:
    owns_lease, cancel_requested = await self._repo.check_control(
        self.task_id, worker_id=self.worker_id)
    if not owns_lease:
        self.cancellation_reason = "lease_lost"
        raise asyncio.CancelledError("Task lease was lost")
    if cancel_requested:
        self._request_cancel("cancelled")
        raise asyncio.CancelledError("Task was cancelled")
```

`check_control`（`task_curd.py:232`）用数据库时钟 `func.clock_timestamp()` 判断 lease，避免各 worker 机器时钟偏差，且**只读不加锁**。领域流水线在多个检查点调用它（见第六章）。

## 五、对账与中断恢复

### 5.1 release_interrupted_owner（优雅关闭）

worker 优雅关闭时 handler 被 cancel，`cancellation_reason != "lease_lost"`，走 `release_interrupted_owner`（`task_curd.py:368`）：

```python
# 在 lease 仍有效的前提下
status = self._fail_interrupted_task(record, error="worker_shutdown: ...", now=now)
# _fail_interrupted_task: status='failed', message='执行中断，无法安全自动恢复',
#   _clear_execution(clear_dedupe=True)  ← 清空 worker_id/lease/dedupe_key
```

清空 `dedupe_key` 是关键：用户重新 enqueue 相同 `kb_id` 的任务不会被去重拦截。

### 5.2 reconcile_expired_leases（崩溃收敛）

worker 非优雅崩溃（kill -9 / OOM / 宕机）时来不及执行 finally，任务停留 `running`、lease 逐渐过期。由 `reconcile_expired_leases`（`task_curd.py:393`）收敛：

```python
filters = [
    TaskRecord.status == "running",
    or_(TaskRecord.lease_expires_at.is_(None),
        TaskRecord.lease_expires_at <= current_time),       # clock_timestamp()
]
result = await session.execute(
    select(TaskRecord).where(*filters).with_for_update(skip_locked=True))  # SKIP LOCKED
for record in result.scalars().all():
    if before_fail is not None:
        await before_fail(session, record, error)           # 触发 failure_handler
    self._fail_interrupted_task(record, error="worker_lease_expired: ...", now=current_time)
```

`FOR UPDATE SKIP LOCKED` 让多个对账实例并发时不抢同一行。收敛后任务 `failed` + `dedupe_key=null`。

### 5.3 reconcile_and_publish_tasks（编排，未接线）

`reconcile_and_publish_tasks`（`task_queue_service.py:41`）是编排入口：

```python
async def reconcile_and_publish_tasks() -> list[tuple[str, str, int]]:
    repository = TaskCRUD()
    reconciled = await repository.reconcile_expired_leases(
        before_fail=finalize_task_failure,                  # 失败回调
    )
    await publish_pending_tasks()                           # 重发 pending
    await repository.prune_terminal()                       # 保留最近 200 条终态
    return reconciled
```

> **缺口提醒**：此函数已实现但全仓库无调用点（grep 确认仅定义处命中）。它依赖一个未提供的周期调度来驱动——见第九章接线示例。常量 `TASK_RECONCILIATION_HEALTH_KEY`（`task_queue_service.py:13`）已定义但同样无代码写入。

## 六、领域 worker 协程层

以知识图谱构建为例（`run_knowledge_graph` → `build_pending_chunks`）。这一层在单个 `process_task` 内部用 asyncio 协程实现多阶段并发流水线。

### 6.1 build_pending_chunks 五阶段流水线

`build_pending_chunks`（`milvus_graph_service.py:230`）的结构：

```
主循环(游标分页) ──→ extraction_queue ──→ [N 个 extraction_worker] ──→ write_queue ──→ [1 个 write_worker] ──→ vector_wakeup ──→ [1 个 vector_worker]
                                                                                                              ↑
                                                         report_progress (5s 周期上报进度)
```

**队列与同步原语**（`milvus_graph_service.py:244`）：

```python
extraction_queue: asyncio.Queue = asyncio.Queue(maxsize=max(worker_count*2, 1))  # 背压
write_queue: asyncio.Queue = asyncio.Queue(maxsize=max(worker_count*2, 1))
structure_done = asyncio.Event()     # 写入阶段结束信号
vector_wakeup = asyncio.Event()      # 唤醒向量 worker
```

`worker_count`（`_get_worker_count`，`milvus_graph_service.py:511`）：LLM 抽取器取 `extractor_options.concurrency_count`（上限 1000），非 LLM 固定 1。

### 6.2 三个领域 worker 协程

**(a) extraction_worker**（`milvus_graph_service.py:267`）—— N 并发，LLM 抽取：

```python
async def extraction_worker(worker_index: int) -> None:
    while True:
        chunk = await extraction_queue.get()
        if chunk is None:
            return
        await context.raise_if_cancelled()                 # 检查点
        try:
            await self._get_chunk_extraction_result(kb_id, chunk, extractor)  # LLM + 3 次重试
            await put_queue_item(write_queue, chunk.chunk_id)
        except Exception:
            extraction_failed += 1
        finally:
            extraction_queue.task_done()
```

**(b) write_worker**（`milvus_graph_service.py:296`）—— 单并发，写 Neo4j + PG：

```python
chunk_id = await write_queue.get()
await context.raise_if_cancelled()                                  # 检查点
extraction_result = await self._get_chunk_extraction_result(...)    # 缓存命中直接返回
entities, triples = await asyncio.to_thread(self.write_chunk_graph, ...)  # Neo4j MERGE 卸载到线程
await self.graph_repo.upsert_chunk_graph(...)                       # PG upsert
await self.chunk_repo.mark_graph_structure_indexed(chunk.chunk_id, ...)
vector_wakeup.set()                                                 # 唤醒向量 worker
```

Neo4j 驱动是同步的，用 `asyncio.to_thread` 卸载到线程池，并由 `_run_neo4j_query_io`（`milvus_graph_service.py:74`）的信号量 `NEO4J_QUERY_OFFLOAD_LIMIT=8` 限制全局并发 Neo4j 会话数，配合 `asyncio.shield` 防止 cancel 时悬挂。

**(c) vector_worker**（`milvus_graph_service.py:383`）—— 单并发，租约认领模式：

```python
while True:
    await context.raise_if_cancelled()                                       # 检查点
    entity_count, triple_count = await asyncio.gather(
        index_vector_batch("entity"), index_vector_batch("triple"))
    if entity_count or triple_count:
        await self.graph_repo.finalize_graph_indexed_chunks(kb_id); continue
    if structure_done.is_set() and not pending and not processing:
        await finalize_graph_indexed_chunks(kb_id); return                   # 收尾
    vector_wakeup.clear()
    await asyncio.wait_for(vector_wakeup.wait(), timeout=1.0)                # 等唤醒或 1s 超时
```

`index_vector_batch`（`milvus_graph_service.py:342`）用 `claim_vector_records`（`SKIP LOCKED` + `lock_token` + 300s lease）认领 `GRAPH_VECTOR_BATCH_SIZE=100` 条向量记录，调 `upsert_graph_records` 生成 embedding 写 Milvus，成功 `mark_vector_records_indexed`，失败 `mark_vector_records_failed`。

### 6.3 检查点分布

`raise_if_cancelled` 在流水线五处调用，形成多点中断检测：

| 检查点            | 位置                          | 作用            |
| ----------------- | ----------------------------- | --------------- |
| `put_queue_item`  | `milvus_graph_service.py:260` | 入队前          |
| extraction_worker | `milvus_graph_service.py:275` | 每次取 chunk 后 |
| write_worker      | `milvus_graph_service.py:304` | 每次取 chunk 后 |
| vector_worker     | `milvus_graph_service.py:386` | 每轮循环        |
| 主循环            | `milvus_graph_service.py:449` | 每页分页前      |

即使某阶段卡住，心跳未续租导致 lease 过期后，下一次检查点也会抛 `CancelledError` 中断。

## 七、并发的设计与实现

并发控制是本框架的设计重点，贯穿"跨进程任务调度"和"单任务内领域流水线"两个层面。本章按层次梳理每一个并发控制点：它解决什么问题、用什么原语、为什么这样选。

### 7.1 并发控制全景

框架的并发控制分布在四个层次，每层用不同原语解决不同问题：

| 层次                 | 控制目标                       | 核心原语                       | 代码位置                      |
| -------------------- | ------------------------------ | ------------------------------ | ----------------------------- |
| 任务级（跨进程）     | 全局同时 running 任务 ≤ 4      | PG advisory lock + count       | `task_curd.py:202`            |
| 任务级（跨进程）     | 重复投递不重复执行             | CAS `WHERE status='pending'`   | `task_curd.py:210`            |
| 领域流水线（单进程） | 抽取并发、写入串行、向量化串行 | asyncio.Queue 背压 + 多 worker | `milvus_graph_service.py:244` |
| 领域流水线（单进程） | 阶段间唤醒与收尾               | asyncio.Event                  | `milvus_graph_service.py:247` |
| 存储访问（单进程）   | Neo4j 同步驱动不阻塞事件循环   | asyncio.to_thread + Semaphore  | `milvus_graph_service.py:74`  |
| 向量认领（跨进程）   | 多 worker 各拿互斥批次         | FOR UPDATE SKIP LOCKED + lease | `knowledge_graph/crud.py`     |
| 对账（跨进程）       | 多实例对账不抢同一行           | FOR UPDATE SKIP LOCKED         | `task_curd.py:393`            |

### 7.2 任务级并发：全局容量闸（advisory lock）

`claim`（`task_curd.py:198`）在认领前先做容量检查。问题背景：多个 worker 进程同时拉到不同 pending 任务，各自想认领，若不加全局闸就会同时 running 超过系统承受能力。解法是用 PostgreSQL 事务级 advisory lock 串行化"running 计数"这一临界区：

```python
async with async_db_session() as session:
    if max_running is not None:
        await session.execute(
            select(func.pg_advisory_xact_lock(func.hashtext("durable-task-capacity")))
        )
        running_count = int(
            await session.scalar(
                select(func.count(TaskRecord.id)).where(TaskRecord.status == "running")
            ) or 0
        )
        if running_count >= max_running:              # =4
            return await session.get(TaskRecord, task_id), False   # 容量满，不认领
    record = await self._lock_task(session, task_id)  # SELECT ... FOR UPDATE
    if record is None or record.status != "pending":
        return record, False                          # 已被别人认领
    record.status = "running"                         # CAS 认领
    ...
```

三个设计要点：

1. **advisory lock 而非表锁**。`pg_advisory_xact_lock` 是事务级、轻量、不产生实际锁行，只让并发事务在此点排队。锁随事务提交自动释放，不会泄漏。相比 `LOCK TABLE` 它不影响其他读写。
2. **容量满不阻塞，直接返回 False**。任务留在 `pending`，由 `publish_pending_tasks` 或 `finally` 里的 `_publish_pending_after_slot_release` 后续重发。worker 不空等，立即去处理下一条 ARQ 消息。
3. **跨进程全局生效**。advisory lock 是数据库级锁，无论多少个 worker 进程连同一个 PG，都受同一个容量闸约束。这不是单进程的 `max_jobs`，而是真正的全局并发上限。

### 7.3 任务级并发：投递幂等（CAS 认领）

ARQ 的 `enqueue_job` 在网络抖动或对账重发时可能重复投递同一条消息，导致两个 worker 同时拉到同一个 `task_id`。框架用 CAS（Compare-And-Swap）保证只认领一次：

```python
record = await self._lock_task(session, task_id)      # SELECT ... FOR UPDATE（行锁）
if record is None or record.status != "pending":
    return record, False                              # 非 pending 拒绝认领
record.status = "running"                             # 同事务内改写并提交
```

`_lock_task` 的行锁保证同一 `task_id` 的两次 claim 串行执行：第一个 worker 拿到行锁，看到 `pending`，改为 `running` 并提交；第二个 worker 拿到行锁时看到 `running`，直接返回 `False`。这是无锁编程里的 CAS 模式在 SQL 上的落地——用 `WHERE status='pending'` 的条件更新实现"只有 pending 才能变 running"的状态机约束。

### 7.4 领域流水线：多级队列与背压

单个任务（如知识图谱构建）内部用 asyncio 协程实现多阶段流水线，通过队列连接各阶段：

```
extraction_queue  ──→  [N 个 extraction_worker]  ──→  write_queue  ──→  [1 个 write_worker]  ──→  vector_wakeup  ──→  [1 个 vector_worker]
```

**队列容量与背压**（`milvus_graph_service.py:244`）：

```python
extraction_queue: asyncio.Queue = asyncio.Queue(maxsize=max(worker_count * 2, 1))
write_queue: asyncio.Queue = asyncio.Queue(maxsize=max(worker_count * 2, 1))
```

`maxsize` 是背压的关键。当 write_queue 满时（写入慢于抽取），`put_queue_item` 的 `await queue.put(item)` 会阻塞，extraction_worker 被迫等待，自然减速。这避免了抽取快、写入慢时无界堆积 chunk 对象撑爆内存。

**背压中的取消检查**（`put_queue_item`，`milvus_graph_service.py:257`）：

```python
async def put_queue_item(queue: asyncio.Queue, item) -> None:
    while True:
        if context is not None:
            await context.raise_if_cancelled()         # 检查点
        try:
            await asyncio.wait_for(queue.put(item), timeout=0.5)
            return                                     # 入队成功
        except TimeoutError:
            continue                                   # 队列满，等 0.5s 再试
```

不用 `await queue.put(item)` 死等，而是 `wait_for(..., timeout=0.5)` + 循环。这样队列满时每 0.5s 就能回到 `raise_if_cancelled` 检查——既背压又不丢失取消响应性。这是"背压"与"取消"两个需求的工程平衡。

**worker_count 的来源**（`_get_worker_count`，`milvus_graph_service.py:511`）：

```python
@staticmethod
def _get_worker_count(config: dict[str, Any]) -> int:
    if (config.get("extractor_type") or "").lower() != "llm":
        return 1                                       # 非 LLM 抽取器固定单并发
    worker_count = int((config.get("extractor_options") or {}).get("concurrency_count") or 1)
    return max(1, min(worker_count, 1000))             # LLM 抽取按配置，上限 1000
```

抽取是 LLM 调用（I/O 密集、可高并发），所以 N 个 extraction_worker 并发；写入涉及 Neo4j + PG（资源敏感、需串行化），所以单 write_worker；向量化涉及 embedding + Milvus（按批次认领），单 vector_worker。并发度按阶段特性差异化设置。

### 7.5 领域流水线：阶段协调（asyncio.Event）

三个阶段不是简单的"前一个做完下一个才开始"，而是用 Event 协调的流水线：

```python
structure_done = asyncio.Event()     # 写入阶段全部结束信号
vector_wakeup = asyncio.Event()      # 唤醒向量 worker
```

**vector_wakeup**——写完即唤醒。write_worker 每完成一个 chunk 的结构写入就 `vector_wakeup.set()`（`milvus_graph_service.py:327`），让 vector_worker 立即开始处理已有向量记录，而不必等所有 chunk 写完。这是"边写边索引"的流水线化，缩短端到端时延。

**vector_worker 的等待循环**（`milvus_graph_service.py:383`）：

```python
while True:
    await context.raise_if_cancelled()
    entity_count, triple_count = await asyncio.gather(
        index_vector_batch("entity"), index_vector_batch("triple"))
    if entity_count or triple_count:
        await self.graph_repo.finalize_graph_indexed_chunks(kb_id); continue   # 有活干就继续
    if structure_done.is_set() and not pending and not processing:
        await finalize_graph_indexed_chunks(kb_id); return                      # 写入结束且无积压，收尾
    vector_wakeup.clear()
    await asyncio.wait_for(vector_wakeup.wait(), timeout=1.0)                  # 等唤醒或 1s 超时
```

`wait_for(..., timeout=1.0)` 的 1s 超时是兜底：即使 wakeup 信号丢失（如 set 发生在 clear 之前的竞态），最多 1s 后也会重新轮询一次 `claim_vector_records`，不会永久阻塞。

**structure_done**——收尾信号。主循环投喂完所有 chunk、extraction_workers 全部退出、write_worker 退出后，主循环 `structure_done.set()` + `vector_wakeup.set()`（`milvus_graph_service.py:474`）。vector_worker 据此判断"没有新数据要来了"，处理完积压后收尾返回。

### 7.6 领域流水线：哨兵关闭与异常收敛

**哨兵关闭**（`milvus_graph_service.py:469`）保证 worker 协程优雅退出：

```python
# 主循环投喂完毕后
for _ in extraction_workers:                         # N 个 None 关闭 N 个 extraction_worker
    await put_queue_item(extraction_queue, None)
await asyncio.gather(*extraction_workers)            # 等所有抽取 worker 退出
await put_queue_item(write_queue, None)              # 1 个 None 关闭 write_worker
await writer_task
structure_done.set()
vector_wakeup.set()
await vector_task                                    # 等向量 worker 收尾
```

每个 worker 的循环取到 `None` 即 `return`。哨兵数量精确等于 worker 数量，保证每个 worker 恰好收到一个关闭信号。

**异常收敛**（`milvus_graph_service.py:477`）：

```python
except BaseException:                                # 包括 CancelledError（任务被取消）
    for task in [*extraction_workers, writer_task, vector_task]:
        task.cancel()                                # 取消所有 worker
    await asyncio.gather(*extraction_workers, writer_task, vector_task,
                         return_exceptions=True)     # 等待取消完成，吞掉取消异常
    raise                                            # 重新抛出原始异常
finally:
    reporter_stop.set()
    await asyncio.gather(reporter_task, return_exceptions=True)   # 收进度上报协程
```

`gather(..., return_exceptions=True)` 是关键：`task.cancel()` 后协程会抛 `CancelledError`，若不吞掉会让 gather 自身失败、遮蔽原始异常。`return_exceptions=True` 把这些取消异常作为结果收集而非抛出，保证原始异常（`raise`）能正确上浮到 `process_task` 的 except 块。

### 7.7 存储访问：Neo4j 同步驱动的线程池卸载

Neo4j 的 Python 驱动是同步的，直接在 asyncio 事件循环里调用会阻塞整个循环（包括 heartbeat 和其他 worker）。解法是 `asyncio.to_thread` 卸载到线程池，配合信号量限制全局并发：

```python
# _run_neo4j_query_io（milvus_graph_service.py:74）
NEO4J_QUERY_OFFLOAD_LIMIT = 8                         # 全局并发 Neo4j 会话上限
_neo4j_offload_semaphore = asyncio.Semaphore(NEO4J_QUERY_OFFLOAD_LIMIT)

async def _run_neo4j_query_io(self, query_fn, ...):
    async with _neo4j_offload_semaphore:              # 限流
        return await asyncio.shield(                  # shield 防 cancel 时悬挂
            asyncio.to_thread(query_fn, ...)
        )
```

三个要点：

1. **`asyncio.to_thread`**：把同步调用丢到默认线程池执行，返回 awaitable，不阻塞事件循环。
2. **`Semaphore(8)`**：防止线程池被 Neo4j 查询打爆。即使有 1000 个 extraction_worker，同时进行的 Neo4j 会话也不超过 8。
3. **`asyncio.shield`**：当外层协程被 cancel 时，`to_thread` 已提交到线程池的同步调用无法真正取消（线程仍在跑）。`shield` 防止 cancel 立即传播，让线程池里的查询跑完再返回，避免半完成状态导致 Neo4j 事务悬挂。

### 7.8 向量记录认领：SKIP LOCKED 租约模式

向量化阶段不把向量记录塞进 asyncio.Queue，而是用数据库层的租约认领。这是为了让多个任务（甚至多个进程）能并行处理同一知识库的向量，同时互不冲突：

`claim_vector_records` 的契约（`knowledge_graph/crud.py`）：

```sql
SELECT ... FROM knowledge_graph_entities
WHERE kb_id = $kb_id AND vector_status = 'pending'
ORDER BY id
LIMIT 100
FOR UPDATE SKIP LOCKED;                              -- 跳过已被其他 worker 锁定的行

UPDATE ... SET vector_status = 'processing',
              vector_lock_token = $random_token,
              vector_locked_until = now + interval '300 seconds'
WHERE id IN (认领的行) AND vector_status = 'pending';
```

- **`FOR UPDATE SKIP LOCKED`**：多 worker 并发认领时，各拿互不重叠的批次，无需协调。被锁的行直接跳过，不等待。
- **`lock_token`**：认领时生成的随机令牌，后续 `mark_vector_records_indexed`/`mark_vector_records_failed` 必须校验 token 匹配才能改状态，防止僵尸 worker 复活后误写。
- **`vector_locked_until`**（300s lease）：认领后若 worker 崩溃，记录停在 `processing`，300s 后由 `reconcile_vectors(mode="failed")` 重置为 `pending`，重新可被认领。

### 7.9 对账：SKIP LOCKED 多实例安全

`reconcile_expired_leases`（`task_curd.py:393`）同样用 `FOR UPDATE SKIP LOCKED`：

```python
result = await session.execute(
    select(TaskRecord).where(*filters).with_for_update(skip_locked=True))
```

多个对账实例（或对账 + 其他写操作）并发时，被锁的过期任务行直接跳过，不会死等。这保证即使误配了多个对账进程，也不会产生锁等待或重复收敛。

### 7.10 槽位释放即时重发

`process_task` 的 `finally` 块（`task_service.py`）有一个常被忽略但重要的并发设计：

```python
finally:
    heartbeat.cancel()
    await asyncio.gather(execution, heartbeat, return_exceptions=True)
    await repo._publish_pending_after_slot_release()   # 释放槽后立即重发 pending
```

任务无论成功、失败还是取消，释放 running 槽位后立即调用 `_publish_pending_after_slot_release` 重发 pending 任务。这让刚腾出的并发容量被迅速填满——**不等对账协程的 30s 周期**。在突发任务堆积场景下，这显著缩短了 pending 任务的等待时延。

### 7.11 并发缺口：publisher pool 无锁惰性单例

`get_arq_pool`（`run_queue_service.py:88`）是模块级单例，但创建时无并发锁：

```python
_arq_pool = None

async def get_arq_pool():
    global _arq_pool
    if _arq_pool is not None:
        return _arq_pool
    _arq_pool = await create_arq_redis_pool()          # 首次并发可能重复创建
    return _arq_pool
```

首次调用时若多个协程并发进入（如多个请求同时 enqueue 任务），可能在 `_arq_pool` 仍为 None 时都通过判断、各自 `create_arq_redis_pool`，产生多个 pool 实例（旧的被覆盖、连接泄漏）。`backend/docs/Redis连接池与ARQ优化建议.md` 已指出此问题，建议加 `asyncio.Lock` 保护首次创建。这是一个已知的待优化点，不影响正确性（多创建的 pool 仍可用），但影响资源效率。

## 八、完整示例：一个知识图谱构建任务的全生命周期

以下示例串联所有层级，展示从发起到完成（及中断恢复）的完整时序。

### 7.1 正常完成路径

```text
T0  API 收到构建请求：
    tasker.enqueue(task_type="knowledge_graph_index", payload={"kb_id":"kb_abc","mode":"all_vectors"})

T1  Tasker._enqueue_task：
    - _dedupe_key("knowledge_graph_index", {"kb_id":"kb_abc"}) → sha256 指纹
    - create_or_get_in_session → INSERT task_records
        (status='pending', dedupe_key=指纹, type='knowledge_graph_index',
         handler_version=1, payload={...})
    - 创建成功 → publish_task(task_id)
        → get_arq_pool() → arq.enqueue_job("process_task", "task-xyz")
        → Redis 队列写入消息 {function:"process_task", args:["task-xyz"]}

T2  ARQ worker 进程拉取消息，调用 process_task(ctx, "task-xyz")：
    - get(task_id) → record(status='pending')
    - get_task_definition("knowledge_graph_index", 1) → TaskDefinition
    - claim(task_id, worker_id="worker-1:uuid", lease_seconds=30, max_running=4)
        → pg_advisory_xact_lock(hashtext("durable-task-capacity"))
        → count(running)=2 < 4 → CAS UPDATE status='running', lease_expires_at=now+30s
    - TaskContext(task_id, owner, payload)
    - handler = import_module("app.ai_services.knowledge_task_service").run_knowledge_graph
    - asyncio.create_task(handler(context))   ← execution
    - asyncio.create_task(_heartbeat_task(...)) ← heartbeat

T3  handler 执行 run_knowledge_graph(context)：
    - context.set_progress(5.0, "开始构建")
    - build_pending_chunks(kb_id, context, mode="all_vectors")
      → 游标分页 list_graph_pending_by_kb_id
      → extraction_queue 投喂 / N 个 extraction_worker 并发 LLM 抽取
      → write_worker 写 Neo4j + PG upsert
      → vector_worker 向量化写 Milvus
      → report_progress 每 5s 上报进度（5%→95%）

T4  心跳并行：每 10s renew_lease → lease_expires_at = now+30s

T5  handler 完成 → execution.result()
    - finish_owned(status="success", result={...}, before_finish=success_handler)
      → UPDATE status='success', finished_at=now, _clear_execution(clear_dedupe=True)

T6  finally：_publish_pending_after_slot_release → 重发其他 pending 任务
```

### 7.2 中断恢复路径（worker 崩溃）

```text
T0-T3  同上，任务 running，已处理 chunk 1-50

T4'  worker 进程被 kill -9：
     - heartbeat 协程随之消失，lease 不再续租
     - task_records 停留 status='running', lease_expires_at=T3+30s

T5'  lease 过期（T3+30s）：

T6'  对账调度触发 reconcile_and_publish_tasks()（需接线，见第九章）：
     - reconcile_expired_leases：
       SELECT ... WHERE status='running' AND lease_expires_at<=now FOR UPDATE SKIP LOCKED
       → 命中 task-xyz
       → _fail_interrupted_task: status='failed', message='执行中断，无法安全自动恢复',
         _clear_execution(clear_dedupe=True)  ← dedupe_key 清空
     - publish_pending_tasks：重发其他 pending
     - finalize_task_failure：按 type 加载 failure_handler 在同一事务执行（图谱任务无 failure_handler）

T7'  前端显示任务失败。用户点击"重新构建"：
     - tasker.enqueue(task_type="knowledge_graph_index", payload={"kb_id":"kb_abc"})
     - dedupe_key 已清空 → 不被去重拦截 → 新 TaskRecord(pending)
     - 重新 claim → running → build_pending_chunks
     - list_graph_pending_by_kb_id 只返回 graph_indexed!=True 的 chunk
       chunk 1-50 已 graph_indexed=True → 跳过
       chunk 51+ 续建：有 extraction_result 的跳过 LLM，已 graph_structure_indexed 的直接补向量
     → 不重复消耗 LLM 调用，从断点续建
```

### 7.3 用户主动取消路径

```text
T0-T3  任务 running

T4'  用户调取消 API → UPDATE cancel_requested=true

T5'  下一轮心跳 renew_lease 返回 cancel_requested=true
     → context._request_cancel("cancelled") → execution.cancel()
     → handler 抛 CancelledError

T6'  process_task except CancelledError, reason=="cancelled":
     - finish_owned(status="cancelled", before_cancel=failure_handler)
```

## 九、当前缺口与接线示例

本仓库已实现 worker 的全部业务逻辑，但 worker 进程当前无法直接启动。下面给出补齐三处缺口的**接线示例**。这些代码是文档示例，需开发者按实际部署方式落地，并非仓库现有源码。

### 8.1 缺口一：ARQ WorkerSettings 进程入口

ARQ worker 进程需要一个 `WorkerSettings` 类把字符串任务名 `"process_task"` 绑定到函数对象，并配置并发参数。典型做法是新建一个模块（如 `backend/app/ai_services/worker.py`）：

```python
"""ARQ worker 进程配置（接线示例，非仓库现有源码）。"""
from arq.connections import RedisSettings

from app.ai_services.task_service import process_task
from app.core.arq_queue_redis import get_arq_redis_settings


class WorkerSettings:
    """arq worker CLI 读取的配置类。

    启动方式：arq app.ai_services.worker.WorkerSettings
    或在 main.py 增加 worker 子命令调用 arq.worker.run_worker。
    """

    # 把字符串任务名绑到函数对象——这是 enqueue_job("process_task", ...) 能被消费的前提
    functions = [process_task]

    # Redis 连接：复用 publisher 侧的配置，保证 worker 与 publisher 连同一队列
    redis_settings: RedisSettings = get_arq_redis_settings()

    # 并发：单个 worker 进程同时执行的任务数上限
    max_jobs = 4                       # 与 DURABLE_TASK_MAX_RUNNING 对齐
    job_timeout = 6 * 60 * 60          # 单 job 超时，与 TASKER_DEFAULT_TIMEOUT_SECONDS 对齐
    queue_name = "arq"                 # ARQ 默认队列名
    keep_result = 0                    # 不保留 ARQ 自身的执行结果（状态全在 PG task_records）
    max_tries = 1                      # ARQ 层不重试（重试由 DB pending + 对账重发实现）

    @staticmethod
    async def on_startup(ctx: dict) -> None:
        from app.core.logger import logger
        logger.info("ARQ worker 启动: {}", ctx.get("worker_id"))

    @staticmethod
    async def on_shutdown(ctx: dict) -> None:
        from app.core.logger import logger
        logger.info("ARQ worker 关闭: {}", ctx.get("worker_id"))
```

启动方式有两种（按部署选择）：

```bash
# 方式一：arq CLI（arq 会自动发现 WorkerSettings）
arq app.ai_services.worker.WorkerSettings

# 方式二：在 main.py 增加 worker 子命令（接线示例）
# @fastapiadmin_cli.command(name="worker")
# def worker(env: EnvironmentEnum = EnvironmentEnum.DEV) -> None:
#     os.environ["ENVIRONMENT"] = env.value
#     from arq import run_worker
#     run_worker("app.ai_services.worker.WorkerSettings")
```

> 关键点：`functions = [process_task]` 是 `enqueue_job("process_task", task_id)` 能被消费的**唯一前提**。缺它，worker 进程拉到消息也无法把字符串名解析回函数。

### 8.2 缺口二：reconcile_and_publish_tasks 周期调度

`reconcile_and_publish_tasks` 已实现但无调用点。两种接线方式：

```python
# 方式一（推荐）：注册为 APScheduler 系统作业
# 在 app/core/ap_scheduler.py 的 _register_system_jobs 中添加：
scheduler.add_job(
    sync_async_wrapper(reconcile_and_publish_tasks),   # 需用 asyncio.run 包裹异步函数
    trigger="interval",
    seconds=30,                                         # 对齐 TASK_RECONCILIATION_SECONDS
    id="durable-task-reconciliation",
    replace_existing=True,
)

# 方式二：在 WorkerSettings.on_startup 中启动 asyncio 后台循环（与 worker 进程同生命周期）
@staticmethod
async def on_startup(ctx: dict) -> None:
    import asyncio
    from app.ai_services.task_queue_service import reconcile_and_publish_tasks, TASK_RECONCILIATION_SECONDS

    async def _loop():
        while True:
            try:
                await reconcile_and_publish_tasks()
            except Exception as e:
                logger.error("对账循环异常: {}", e)
            await asyncio.sleep(TASK_RECONCILIATION_SECONDS)

    ctx["reconciliation_task"] = asyncio.create_task(_loop())

@staticmethod
async def on_shutdown(ctx: dict) -> None:
    task = ctx.get("reconciliation_task")
    if task:
        task.cancel()
```

> 方式二更贴合"worker 进程负责对账"的语义——对账与任务执行同进程，lease 收敛后立即在同一进程重发 pending。方式一则让对账与 Web 服务同进程（APScheduler 已在 `lifespan` 中随 Web 启动），适合不想单独跑 worker 进程的场景。

### 8.3 缺口三：ARQ pool 生命周期接入 lifespan

`close_queue_clients()`（`run_queue_service.py:249`）已定义但 `lifespan`（`init_app.py:65`）关闭段未调用。补齐：

```python
# app/init_app.py lifespan 关闭段（在 async_engine.dispose() 之前添加）：
try:
    await SchedulerUtil.shutdown(wait=True)
    ...
    from app.ai_services.run_queue_service import close_queue_clients
    await close_queue_clients()              # 关闭 ARQ pool + 异步 Redis 客户端
    logger.info("✅ ARQ 队列客户端已关闭")
    await async_engine.dispose()
    ...
```

### 8.4 接线后的完整运行拓扑

```
┌─────────────────────────┐     ┌──────────────────────────────────────┐
│ Web 进程 (uvicorn run)   │     │ ARQ worker 进程 (arq WorkerSettings)  │
│                         │     │                                      │
│ API → Tasker.enqueue    │     │ functions=[process_task]             │
│  → create TaskRecord    │     │  ↓ 拉取 Redis 队列                    │
│  → enqueue_job ─────────┼────→│  ↓ process_task: claim→执行→收尾      │
│                         │     │  ↓ on_startup: 对账循环(30s)          │
│ APScheduler (lifespan)  │     │                                      │
│  可选: 对账作业(方式一)  │     └──────────────────────────────────────┘
│                         │
│ lifespan 关闭:          │
│  close_queue_clients()  │
└─────────────────────────┘
            │
            ↓
   PostgreSQL (task_records 状态中枢) + Redis (投递信封)
```

## 十、关键文件索引

| 文件                                                                     | 作用                                                                 |
| ------------------------------------------------------------------------ | -------------------------------------------------------------------- |
| `backend/main.py:47`                                                     | CLI 入口，仅 `run`(Uvicorn)/`revision`/`upgrade`，**无 worker 命令** |
| `backend/app/init_app.py:23`                                             | `lifespan`，启动 DB/APScheduler/Redis/限流器，**未接 ARQ pool 关闭** |
| `backend/app/ai_services/task_service.py:427`                            | `process_task` ARQ 任务函数（claim/执行/收尾编排）                   |
| `backend/app/ai_services/task_service.py:62`                             | `TaskContext`（进度/取消/lease/raise_if_cancelled）                  |
| `backend/app/ai_services/task_service.py:369`                            | `_heartbeat_task` 心跳协程                                           |
| `backend/app/ai_services/task_service.py:146`                            | `Tasker` 发布门面（enqueue/create_in_session）                       |
| `backend/app/ai_services/task_service.py:363`                            | `_dedupe_key` 去重指纹                                               |
| `backend/app/ai_services/task_service.py:26`                             | `TASKER_DEFAULT_TIMEOUT_SECONDS`(6h)、`DURABLE_TASK_MAX_RUNNING`(4)  |
| `backend/app/ai_services/task_queue_service.py:10`                       | lease/heartbeat/reconcile 常量（30s/10s/30s）                        |
| `backend/app/ai_services/task_queue_service.py:17`                       | `publish_task`（enqueue_job 投递信封）                               |
| `backend/app/ai_services/task_queue_service.py:41`                       | `reconcile_and_publish_tasks`（**已实现未接线**）                    |
| `backend/app/ai_services/task_queue_service.py:52`                       | `publish_pending_tasks` 批量重发                                     |
| `backend/app/ai_services/task_registry.py:47`                            | `_TASK_DEFINITIONS` 注册表（task_type→TaskDefinition）               |
| `backend/app/ai_services/task_registry.py:27`                            | `TaskDefinition.load_handler`（惰性 import_module 加载）             |
| `backend/app/ai_services/crud/task_curd.py:183`                          | `claim`（advisory lock + 容量闸）                                    |
| `backend/app/ai_services/crud/task_curd.py:232`                          | `check_control`（只读 lease 检查）                                   |
| `backend/app/ai_services/crud/task_curd.py:262`                          | `renew_lease`（心跳续租）                                            |
| `backend/app/ai_services/crud/task_curd.py:368`                          | `release_interrupted_owner`（优雅关闭收敛）                          |
| `backend/app/ai_services/crud/task_curd.py:393`                          | `reconcile_expired_leases`（崩溃收敛）                               |
| `backend/app/ai_services/crud/task_curd.py:484`                          | `_clear_execution`（清空 worker_id/lease/dedupe_key）                |
| `backend/app/ai_services/knowledge_task_service.py`                      | 领域 handler（run_knowledge_graph 等分发器）                         |
| `backend/app/ai_services/run_queue_service.py:88`                        | `get_arq_pool`（惰性单例 publisher pool）                            |
| `backend/app/ai_services/run_queue_service.py:249`                       | `close_queue_clients`（**已定义未接入 lifespan**）                   |
| `backend/app/core/arq_queue_redis.py:22`                                 | `get_arq_redis_settings`（RedisSettings 构建器）                     |
| `backend/app/core/arq_queue_redis.py:35`                                 | `create_arq_redis_pool`（publisher pool 创建）                       |
| `backend/app/plugin/module_knowledge/graphs/milvus_graph_service.py:230` | `build_pending_chunks` 五阶段流水线                                  |
| `backend/app/plugin/module_knowledge/graphs/milvus_graph_service.py:267` | extraction_worker                                                    |
| `backend/app/plugin/module_knowledge/graphs/milvus_graph_service.py:296` | write_worker                                                         |
| `backend/app/plugin/module_knowledge/graphs/milvus_graph_service.py:383` | vector_worker                                                        |
| `backend/app/core/ap_scheduler.py:674`                                   | `_register_system_jobs`（**未注册对账作业**）                        |
