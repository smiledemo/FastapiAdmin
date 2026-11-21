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
