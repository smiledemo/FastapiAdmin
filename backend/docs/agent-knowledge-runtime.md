# Agent 与知识库运行时

知识库类型在 `app.plugin.module_knowledge.runtime` 注册，当前提供 Milvus。
`KnowledgeBaseFactory` 负责类型注册和创建，`KnowledgeBaseManager` 按类型缓存执行器。
业务服务和 Agent 工具统一使用同一运行时，工作目录保持为
`backend/saves/knowledge_base_data/milvus_data`。构造执行器不会连接向量库。

```python
from app.plugin.module_knowledge.runtime import knowledge_base

# user 必须是 AgentUser；查询仍复用系统用户的租户和知识库共享权限。
databases = await knowledge_base.get_databases_by_user(user)

# 调用方先确认 kb_id 在当前用户及当前会话启用的知识库集合中。
result = await knowledge_base.retrieve(kb_id, query)
```

管理器的执行接口不承担用户授权；HTTP 服务使用现有 AuthSchema 权限校验，
Agent 工具使用当前用户可见且会话启用的知识库集合校验。
管理器每次检索重新读取数据库配置，执行器缓存不缓存授权或检索参数。

Agent 用户通过 `get_agent_user(db, uid)` 读取系统有效用户，再转换为 `AgentUser`。
Agent uid 统一使用系统用户主键的字符串形式，禁止将 AgentUser 当作 ORM 模型查询。
业务会话统一使用 `app.core.database.async_db_session`，提交和回滚遵循项目既有约定。

LangGraph checkpoint 与 Yuxi 一致使用 PostgreSQL：需要配置
`DATABASE_TYPE=postgres`，连接参数复用项目数据库配置。首次构图按需创建 checkpoint 表，
跨进程初始化由 PostgreSQL advisory lock 串行保护；API 和 worker 退出时关闭连接池。
MySQL、SQLite 仍可用于既有业务会话，但不提供 Agent checkpoint 降级。
依赖已加入 `pyproject.toml`、`requirements.txt` 和 `uv.lock`。

验证命令：

```bash
uv run pytest tests/test_agent_knowledge_runtime.py tests/test_knowledge_base_by_uid.py tests/test_database_session.py -q
```

上述测试覆盖本地运行时、用户快照、SQLite 文件搜索与权限查询回归；真实 PostgreSQL
checkpoint、Milvus 和 MinIO 的端到端行为需要对应服务环境进行验证。
