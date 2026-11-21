# LangGraph checkpoint 的作用与用法

本文基于本项目的 `backend/app/plugin/module_agents/checkpoint.py`，说明 PostgreSQL checkpoint 的用途、接入方式和示例。

## 1. checkpoint 是什么

checkpoint 是 LangGraph 在图执行过程中保存的状态快照。图在执行步骤（super-step）边界持久化状态及继续执行所需的信息，后续可以读取状态、延续同一会话，或恢复被中断的执行。

如果图状态包含 `messages`，它就能保存消息历史；如果包含审批结果、任务进度等字段，也能一起保存。实际保存哪些内容，取决于图的 State 定义。

典型用途：

- **多轮会话**：下一次请求使用相同 `thread_id`，加载该线程已有状态。
- **中断与恢复**：配合 `interrupt()` 和 `Command(resume=...)` 实现人工审批。
- **状态查看与排查**：读取当前状态或历史快照，了解图执行到了哪里。
- **进程重启后的状态恢复**：PostgreSQL 数据仍在时，新进程可以加载相同线程的状态；仍需要调用方重新发起执行，checkpoint 本身不会自动调度任务。

checkpoint 不会自动把所有 Python 变量和运行时对象都保存下来。`context`、数据库会话、模型客户端、连接池等需要由调用方在每次运行时重新准备。它也不能替代项目的消息表、Run 状态、任务队列和业务权限校验。

## 2. 两个依赖各自负责什么

```python
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg_pool import AsyncConnectionPool
```

| 组件 | 作用 |
| --- | --- |
| `AsyncPostgresSaver` | LangGraph 的异步 PostgreSQL checkpoint 存储实现，负责读写图状态、快照及相关执行信息 |
| `AsyncConnectionPool` | 管理并复用 PostgreSQL 异步连接，限制并发连接数，供 saver 使用 |

在 `backend` 目录安装：

```bash
uv add "langgraph-checkpoint-postgres>=3.0,<4" "psycopg-pool>=3.3,<4"
```

项目已有依赖声明和锁文件时，可使用 `uv sync --locked` 安装。

## 3. 当前项目的实现

相关源码：

- [checkpoint.py](../app/plugin/module_agents/checkpoint.py)：连接池、saver、表初始化和资源释放。
- [base.py](../app/plugin/module_agents/base.py)：`BaseAgent._get_checkpointer()` 获取 saver；运行时传入 `thread_id`。
- [chatbot/graph.py](../app/plugin/module_agents/buildin/chatbot/graph.py)：创建 Agent 时传入 `checkpointer`。
- [init_app.py](../app/init_app.py)、[worker.py](../app/ai_services/worker.py)：进程关闭时释放连接池。

调用流程：

```text
Agent 构图
  → await BaseAgent._get_checkpointer()
  → await get_checkpointer()
  → 首次调用：创建连接池，初始化 checkpoint 表
  → 返回新的 AsyncPostgresSaver，共用进程内连接池
  → 构图时传入 checkpointer
  → 运行时通过 configurable.thread_id 读写对应线程的状态
```

`get_checkpointer()` 的关键行为：

1. 要求 `DATABASE_TYPE=postgres`，连接参数复用项目数据库配置。
2. 进程内使用 `asyncio.Lock` 避免重复创建连接池。
3. 连接池配置 `autocommit=True`；初始化表结构需要此配置。
4. 使用 PostgreSQL advisory lock 串行保护跨进程的 `setup()`。
5. 每次调用返回独立 saver；多个 saver 共用有界连接池。
6. 初始化失败时关闭新建连接池并抛出异常，后续调用可以重新尝试。

应用关闭时调用 `close_checkpointer()`。普通请求结束时不关闭共享池；独立脚本退出时需要自行关闭。

### 与 Yuxi 的对应关系

Yuxi 将这些能力放在 `backend/package/yuxi/storage/postgres/manager.py` 的 `PostgresManager` 中：

- `initialize()` 创建 `langgraph_pool`。
- `get_langgraph_checkpointer()` 返回 `AsyncPostgresSaver`。
- `setup_langgraph_checkpointer()` 初始化表并使用 advisory lock。
- `close()` 关闭连接池。

Yuxi 的 `backend/package/yuxi/agents/base.py` 通过 `pg_manager` 获取 saver；`storage_migration.py` 调用表初始化。本项目抽取为独立 `checkpoint.py`，并改成首次构图时按需初始化，未复制 Yuxi 的整个 PostgreSQL 管理器。

## 4. 数据库配置

在所选项目环境文件，例如 `backend/env/.env.dev` 中配置：

```dotenv
DATABASE_TYPE=postgres
DATABASE_HOST=127.0.0.1
DATABASE_PORT=5432
DATABASE_USER=your_app_user
DATABASE_PASSWORD=your_password
DATABASE_NAME=your_app_database
POOL_SIZE=10
```

数据库需提前存在，账号需具备 checkpoint 表的创建、迁移和读写权限。`setup()` 创建所需表，不负责创建 PostgreSQL 数据库。

当前实现复用业务数据库配置，没有单独的 checkpoint 数据库地址。把 `DATABASE_TYPE` 从 MySQL 改成 PostgreSQL 会同时改变业务数据库连接，需准备相应业务库，不能仅为运行示例直接切换生产配置。

独立脚本从 `backend` 运行，并在导入项目配置前设置环境：

```bash
ENVIRONMENT=dev uv run python checkpoint_demo.py
```

## 5. 示例一：保存并恢复多轮会话

下面的示例不调用大模型，只使用一个简单节点演示消息历史如何跨请求保留。保存为 `backend/checkpoint_demo.py`，使用已配置好的开发 PostgreSQL 运行。

```python
import asyncio
import uuid

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END, START, MessagesState, StateGraph

from app.plugin.module_agents.checkpoint import close_checkpointer, get_checkpointer


async def reply(state: MessagesState):
    """统计当前状态中累计收到的用户消息。"""
    count = sum(isinstance(message, HumanMessage) for message in state["messages"])
    return {"messages": [AIMessage(content=f"已收到第 {count} 条用户消息")]}


def build_graph(checkpointer):
    """构建使用持久化存储的示例图。"""
    builder = StateGraph(MessagesState)
    builder.add_node("reply", reply)
    builder.add_edge(START, "reply")
    builder.add_edge("reply", END)
    return builder.compile(checkpointer=checkpointer)


async def main():
    # 每次演示创建独立线程；真实应用从已授权的会话记录中取得 thread_id。
    thread_id = f"checkpoint-demo-{uuid.uuid4()}"
    config = {"configurable": {"thread_id": thread_id}}
    try:
        graph = build_graph(await get_checkpointer())
        first = await graph.ainvoke(
            {"messages": [HumanMessage(content="你好")]}, config=config
        )
        print(first["messages"][-1].content)  # 已收到第 1 条用户消息

        # 重新构图并使用新的 saver，验证状态来自 PostgreSQL。
        restored_graph = build_graph(await get_checkpointer())
        second = await restored_graph.ainvoke(
            {"messages": [HumanMessage(content="继续聊")]}, config=config
        )
        print(second["messages"][-1].content)  # 已收到第 2 条用户消息

        snapshot = await restored_graph.aget_state(config)
        print(len(snapshot.values["messages"]))  # 4：两条用户消息和两条回复
        print(snapshot.next)  # ()：当前图已执行结束

        async for history in restored_graph.aget_state_history(config):
            print(history.config["configurable"]["checkpoint_id"])
    finally:
        await close_checkpointer()


if __name__ == "__main__":
    asyncio.run(main())
```

这里能追加历史消息，是因为 `MessagesState` 的 `messages` 字段使用消息合并 reducer。普通 State 字段如果没有 reducer，通常由新值覆盖旧值，不会自动追加。

跨进程恢复时，保留并使用同一个 `thread_id`，重建兼容的图并重新传入运行所需 context。示例中的随机 ID 只用于隔离每次演示；每次都换 ID 就会创建新会话。

## 6. 示例二：人工审批后恢复执行

`interrupt()` 会暂停图并保存状态，调用方取得审批结果后，用同一线程执行 `Command(resume=...)`。以下函数可放到上面的示例脚本中，并在 `main()` 的 `try` 块内调用 `await approval_demo()`。

```python
from typing import TypedDict

from langgraph.types import Command, interrupt


class ApprovalState(TypedDict):
    action: str
    approved: bool


async def ask_approval(state: ApprovalState):
    """暂停执行，等待外部提供审批结果。"""
    approved = interrupt({"question": "是否继续？", "action": state["action"]})
    return {"approved": bool(approved)}


async def approval_demo():
    builder = StateGraph(ApprovalState)
    builder.add_node("approval", ask_approval)
    builder.add_edge(START, "approval")
    builder.add_edge("approval", END)
    graph = builder.compile(checkpointer=await get_checkpointer())
    config = {"configurable": {"thread_id": f"approval-demo-{uuid.uuid4()}"}}

    paused = await graph.ainvoke(
        {"action": "生成月度报表", "approved": False}, config=config
    )
    print(paused["__interrupt__"][0].value)  # 展示待审批内容

    # 真实应用在这里等待用户操作，并校验审批人和线程权限。
    completed = await graph.ainvoke(Command(resume=True), config=config)
    print(completed["approved"])  # True
```

恢复时，发生中断的节点会从头执行，`interrupt()` 返回传入的恢复值。因此，中断前的外部副作用可能再次执行。写文件、发送请求、扣款等动作应安排在合适的节点边界，并通过业务幂等机制防止重复；checkpoint 不保证外部副作用只执行一次。

## 7. 在项目 Agent 中接入

继承 `BaseAgent` 的 Agent 可以直接使用现有方法：

```python
# get_graph() 内，builder 是已配置节点和边的 StateGraph。
graph = builder.compile(checkpointer=await self._get_checkpointer())
```

如果使用 LangChain 的 `create_agent()`，传入同一个参数：

```python
# model、tools、state_schema 均由当前 Agent 准备。
graph = create_agent(
    model=model,
    tools=tools,
    state_schema=state_schema,
    checkpointer=await self._get_checkpointer(),
)
```

项目 `BaseAgent` 运行图时使用：

```python
config = {
    "configurable": {
        "thread_id": context.thread_id,
        "uid": context.uid,
    }
}
result = await graph.ainvoke(
    {"messages": messages},
    context=context,
    config=config,
)
```

`thread_id` 决定读取哪一个线程的 checkpoint。普通续聊通常只传新增消息，由图的消息 reducer 合并历史；不要在未理解消息 ID 和 reducer 行为时反复提交完整历史。

**`uid` 不是 PostgreSQL saver 自动执行的权限隔离字段。** 调用方必须验证当前用户对线程的所有权，避免不同用户共用 `thread_id`。历史 checkpoint 读取和恢复也需要相同的权限校验。`checkpoint_ns` 和 `checkpoint_id` 分别用于命名空间和特定快照定位，也不能替代权限控制。

## 8. 常见问题

| 现象 | 检查项 |
| --- | --- |
| 报“Agent checkpoint 需要 PostgreSQL” | 当前加载环境的 `DATABASE_TYPE` 是否为 `postgres` |
| 找不到 `langgraph.checkpoint.postgres` 或 `psycopg_pool` | 是否在正确的 backend 虚拟环境中安装依赖 |
| 下一轮没有历史消息 | 构图是否传入 saver；两次 `thread_id` 是否一致；State 是否声明消息合并 reducer |
| 连接失败或首次调用超时 | PostgreSQL 地址、账号、网络、数据库是否存在，以及连接池是否耗尽 |
| 初始化表时报权限错误 | 账号是否有创建和迁移 checkpoint 表的权限 |
| 重启后没有自动继续任务 | checkpoint 只保存恢复依据；仍需项目队列或调用方触发恢复 |
| 恢复时重复执行了某个动作 | 节点恢复会重放部分逻辑；检查副作用边界及业务幂等处理 |

checkpoint 中可能包含消息和工具结果，需要按业务要求管理数据库访问权限、备份和保留周期。当前 `checkpoint.py` 不包含自动清理历史 checkpoint 的逻辑。

## 9. 验证范围

示例用于说明本项目的 API 用法，不依赖大模型、Milvus 或 MinIO，但需要真实 PostgreSQL。编写本文时已进行 Python 示例语法和文档相对链接检查；未执行真实 PostgreSQL 保存、恢复及审批示例。
