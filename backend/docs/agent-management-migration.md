# 智能体管理与定时任务

入口：侧栏「智能体管理」，URL `/ai/agents`；定时任务为 `/ai/agents?tab=schedules`。

## 运行

在 backend 环境中执行 `alembic upgrade head`，然后启动 API 和 `python main.py worker --env=dev`。Worker 与 API 必须使用相同的数据库、Redis、模型供应商、工作目录与 checkpoint 配置。前端需要 Node >= 20.19。

新增迁移 `20261118_scheduled_agents` 创建任务、触发快照表及 Project 所有者复合约束，并给 AgentRun 增加失败原因字段。已有数据库未应用迁移前不要启动调度 Worker。本次没有对开发数据库执行迁移，也没有调用真实模型。

## 迁移边界

参考 `Yuxi/web/src/views/AgentManageView.vue` 的智能体与定时任务两个页签。保留智能体/子智能体分组、内置智能体不可删除、服务端共享权限、配置默认值与资源补丁保留规则。界面适配当前项目的 Element Plus，认证使用系统用户主键转换后的 AgentUser，接口挂在 `/agents`。

Cron 转换、自动保存状态机、重试请求 ID、任务校验、幂等创建、修改计划重算、暂停/恢复、跳过重叠运行、运行快照、失败恢复和软删除来自参考实现。新模块单独按 UTC 格式化无时区时间，避免当前项目旧时间工具的上海时区兼容规则产生偏移。

当前工程没有完整的统一 Agent 请求提交/执行入口，因此 `scheduled/execution.py` 将快照持久化为独立 Conversation、输入消息、AgentRunRequest、AgentRun，再由 ARQ 执行注册后端。DB 中 pending 运行作为投递 outbox，Redis 故障后可重投；租约到期的执行标为失败，防止后续任务永久阻塞。Project 与历史会话接口只读取当前用户数据。历史对话及「去对话」使用新增的 `/ai/agents/chat` 入口。

本次对话入口展示消息及运行结果；工具审批中断可显式允许或拒绝后恢复，后端校验任务所有者、运行状态、决策数量及每个工具允许的审批动作。真实模型、沙箱、Redis 及外部工具需要在部署环境联调。

## 验证

- 后端：`python -m pytest tests/test_scheduled_agent_service.py tests/test_agent_management_routes.py tests/test_scheduled_agent_execution.py -q`。
- 前端算法：`node --test src/views/module_ai/agent_manage/*.node-test.mjs`。
- 前端：`pnpm type-check`、`pnpm vite build --mode dev`。

服务测试复用参考用例；数据库集成覆盖幂等创建、所有者隔离、禁止重叠、不可变执行快照、Worker 结果落库及软删除保留历史。HTTP 测试覆盖响应协议、字段校验和内置/只读智能体权限；真实外部运行不在这些测试范围内。

## 对话工作台迁移

- 原 Yuxi `ConversationNavSection.vue`、`AgentChatComponent.vue` 的导航与对话交互适配至 `frontend/web/src/views/module_ai/agent_chat/`，使用 Element Plus、系统用户 ID 和统一响应协议。
- 原聊天菜单页面路径 `module_ai/chat/index` 保持可用；智能体对话入口 `module_ai/agent_manage/AgentChat` 也复用此工作台。独立配置时可使用 `module_ai/agent_chat/index`。
- 查看和使用工作台需要 `module_ai:chat:query`（或已授予的智能体管理、定时任务权限）；资源本身仍检查当前用户的所有权及智能体共享范围。不会自动创建、移动或授权菜单。
- 后端接口位于 `/agents/chat-workspace`。项目名称保存在新增的 `agent_project_details` 表中，已有 `projects` 表无需加列；项目和对话删除为软删除，工作目录保留。
- 流式执行和排队依赖现有 ARQ Worker 与 Redis；发布代码后需同时重启后端和 Worker。浏览器断开事件流不会终止后台运行；明确的停止操作才会取消运行。
- 新增测试覆盖项目/会话所有权、文件路径和符号链接隔离、审计消息过滤、队首调度、流解析、取消清理、草稿隔离与幂等重试。测试使用替身模型，尚未连接实际模型服务进行端到端验证。
- 旧 Agno 会话、WebSocket 聊天、会话记忆管理页、悬浮 AI 助手及其操作回调已移除；当前聊天入口只使用迁移后的工作台。历史数据库记录不在此次代码清理中物理删除。
