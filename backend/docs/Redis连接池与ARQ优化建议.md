# Redis 连接池与 ARQ 优化建议

本文基于当前 `app/core/arq_queue_redis.py`、`app/ai_services/run_queue_service.py` 和
`app/core/database.py` 的实现给出优化建议，仅说明方案，不包含代码修改。

## 当前连接池

同一个 API 进程中，当前会按需创建以下 Redis 客户端/连接池：

| 连接池 | 创建位置 | 当前用途 |
| --- | --- | --- |
| 主业务 Redis | `database.redis_connect()` → `app.state.redis` | 缓存、会话、限流等项目通用 Redis 操作 |
| AI 普通 Redis | `arq_queue_redis.get_async_redis_client()` | 取消信号、Redis Stream 事件 |
| ARQ Redis | `arq_queue_redis.create_arq_redis_pool()` | `enqueue_job()` 投递 ARQ 任务 |

其中主业务 Redis 与 AI 普通 Redis 都是 `redis.asyncio.Redis`，配置也基本相同，因此它们是
**重复连接池**。ARQ Redis 返回的是 `ArqRedis`，带有 `enqueue_job()` 等 ARQ 能力，应单独保留。

> ARQ Worker 是独立进程时，Worker 自己持有 Redis 连接池是正常的，不能与 Web API 进程共享；
> 本文讨论的是同一个 API 进程内的重复连接。

## 推荐架构

一个 API 进程只保留两类连接池：

```text
FastAPI lifespan
├─ app.state.redis              普通业务 Redis（唯一）
│  ├─ 通用缓存、会话、限流
│  └─ AI 取消 Key、Redis Stream 事件
└─ ARQ pool (ArqRedis)          仅用于 enqueue_job()
```

具体职责如下：

| 场景 | 使用的客户端 |
| --- | --- |
| `GET`、`SET`、`DEL`、Hash、Stream、取消信号、缓存 | `app.state.redis` |
| `enqueue_job()` 投递 ARQ 任务 | ARQ pool（`ArqRedis`） |
| ARQ Worker 消费任务 | Worker 进程自身的 ARQ Redis pool |

## 建议一：复用主业务 Redis

取消信号和 Run Event Stream 只使用普通 Redis 命令，不需要 ARQ 特有能力。因此建议移除或停止
使用 `arq_queue_redis.py` 中这套普通客户端：

```text
_async_redis_client
create_async_redis_client()
get_async_redis_client()
close_async_redis_client()
```

改为在应用启动阶段将 `app.state.redis` 注入 `run_queue_service` 一次；后续
`publish_cancel_signal()`、`wait_for_cancel_signal()`、`append_run_stream_event()` 等函数从该模块
持有的客户端直接操作 Redis。实现模式可参见 `Redis使用说明.md` 中“Service 内部直接使用 Redis”。

这样每个 API 进程减少一个普通 Redis 连接池，也避免相同业务存在两套 URL、超时和连接数配置。

## 建议二：统一由 lifespan 管理生命周期

ARQ pool 当前在第一次调用 `get_arq_pool()` 时创建，但 `close_queue_clients()` 没有被应用的
`lifespan()` 调用。建议将资源管理集中到应用生命周期：

1. 启动阶段：创建主业务 Redis，并初始化 `run_queue_service`；按需或预先创建 ARQ pool。
2. 运行阶段：普通 Redis 操作使用 `app.state.redis`，投递任务使用 ARQ pool。
3. 关闭阶段：先关闭 ARQ pool，再关闭主业务 Redis。

关闭 ARQ pool 时不建议完全吞掉异常；至少记录 warning，避免连接释放失败没有任何可见日志。

## 建议三：避免 ARQ pool 的并发重复创建

`run_queue_service.get_arq_pool()` 当前逻辑是“检查全局变量为空后创建”。首次并发投递任务时，
多个协程可能同时看到 `_arq_pool is None`，并分别执行 `create_arq_redis_pool()`；后创建的 pool
会覆盖前一个引用，前一个 pool 也可能无法被统一关闭。

两种解决方式任选其一：

1. 在 `lifespan()` 启动阶段预创建一次 ARQ pool。这是推荐方案，生命周期最明确。
2. 保留惰性创建，但使用 `asyncio.Lock` 与双重检查，模式与当前
   `get_async_redis_client()` 的锁保护一致。

## 建议四：拆分连接数配置

主业务 Redis、AI 普通 Redis 和 ARQ pool 当前都复用了 `settings.POOL_SIZE`。该配置同时还用于
数据库连接池，无法按资源类型独立调优。

建议新增独立配置：

```text
REDIS_MAX_CONNECTIONS      # app.state.redis
ARQ_MAX_CONNECTIONS        # API 进程的 ARQ publisher pool
```

Worker 的并发数与 Redis 连接消耗应单独评估。部署多个 Uvicorn worker 或多个 API 副本时，每个
进程都会各自拥有连接池，Redis 最大客户端连接数应按总进程数计算。

## 建议五：统一 Redis URL 来源

当前主业务 Redis 使用 `settings.REDIS_URI`，ARQ 配置优先使用 `settings.REDIS_URL`，其次才是
`settings.REDIS_URI`。如果两项同时存在且值不同，缓存/会话与队列/取消信号可能进入不同 Redis
实例或不同逻辑库，行为难以排查。

建议提供一个唯一的、规范化后的 Redis URL 配置入口，主业务 Redis 和 ARQ 均从它读取；如确实
需要隔离队列 Redis，应显式增加 `ARQ_REDIS_URL`，而不是依赖两个通用配置的优先级差异。

## 额外确认：`Redis.from_url()` 不应使用 `await`

当前依赖版本为 `redis 5.3.1`。该版本中 `Redis.from_url()` 是同步工厂方法：它只创建客户端与
连接池对象，不会立即执行 Redis 网络命令。因此：

```python
# 不正确
rd = await Redis.from_url(...)

# 正确：创建客户端不需要 await
rd = Redis.from_url(...)

# 真正访问 Redis 时才需要 await
await rd.ping()
```

`app/core/database.py` 的 `redis_connect()` 当前对 `Redis.from_url()` 使用了 `await`，在
`redis 5.3.1` 下会触发 `TypeError: object Redis can't be used in 'await' expression`。这是独立于
ARQ 的启动初始化问题，建议优先验证并修正。

## 实施优先级

1. 确认并修正主业务 Redis 初始化中 `Redis.from_url()` 的 `await`。
2. 让 AI 普通 Redis 操作复用 `app.state.redis`，移除重复普通连接池。
3. 将 ARQ pool 初始化与关闭接入 `lifespan()`。
4. 为 ARQ pool 增加启动预创建或并发创建锁。
5. 拆分 Redis/ARQ 连接数配置，并统一 URL 来源。
