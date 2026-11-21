# 智能体扩展迁移

参考 `Yuxi/web/src/views/ExtensionsView.vue` 及其 extensions 子组件，在当前后台提供 `/ai/extensions`（侧栏“智能体扩展”）。技能、工具、MCP 使用 Element Plus；参考项目源码未修改。

## 保持的行为

- 所有登录用户可以查看技能；工具和 MCP 标签仅管理员可见。
- 技能保留推荐套件、上传 ZIP/SKILL.md、远程仓库/搜索、安装草稿确认、个人与共享安装、预览、批量删除、启停、文件和目录管理、导出、共享范围及运行依赖。
- 个人技能覆盖同名共享技能，且不加载工具/MCP/技能依赖。共享安装仅管理员可执行。资源读取和修改仍由技能服务校验拥有者及读/管理范围。
- 内置技能文件与依赖只读；可调整启用状态。共享范围继续使用 version 2 的 read_scope/manage_scope，允许关闭共享范围。
- MCP 保留已添加/可添加分组、内置项添加/移除、自定义项增删改、连接测试及工具启停。内置连接配置由代码维护；历史 stdio 必须迁移为 SSE/Streamable HTTP。

## 后端接口核查

动态插件路由为接口增加 `/agents` 前缀；前端继续使用现有 Axios 的 token、代理和错误协议。

| 路由前缀 | 数量 | 处理 |
| --- | ---: | --- |
| `/agents/skills` | 11 | 使用已有技能接口，对齐参考项目的登录用户/管理员授权边界 |
| `/agents/system/skills` | 16 | 保留原 15 项接口，增加共享范围选择所需的 access-options |
| `/agents/system/tools` | 2 | 从参考控制器迁移列表、选项接口，调用已有工具服务 |
| `/agents/system/mcp-servers` | 10 | 从参考控制器迁移配置、连接及工具管理接口，调用已有 MCP 服务 |

扩展响应保留 `success/data/summary/allowed_access_levels/enabled/message` 字段，同时补充当前 Axios 要求的 `code=0/msg`。文件导出仍返回 ZIP；上传 FormData 不继承 JSON Content-Type。请求沿用参考 fetch 不主动超时的行为。

共享范围选项只返回用户标识、展示名和部门资料；普通管理员仅获取本部门人员，有租户上下文时限制在当前租户。其他普通用户使用自身资料作为默认指定人。

技能服务和 Agent 配置中的 AgentCRUD 改为使用时导入，避免控制器独立加载时出现循环导入。应用启动时同步内置技能与 MCP 定义，保持参考项目的初始化行为；无需为本次迁移新增表结构。

## 验证

- 前端 `vue-tsc --noEmit --skipLibCheck`、生产构建、ESLint、Prettier、Stylelint。
- `vitest run src/views/module_ai/extensions/extensions.spec.js`：API 路径与返回字段、ZIP 导出、multipart 上传、共享范围校验、安装确认与取消清理。
- 后端 `python -m unittest discover -s tests -p test_extension_routes.py`：实际 ASGI HTTP 路由测试；业务服务替身隔离数据库和远程连接，覆盖响应协议、普通用户脱敏/拒绝、历史 stdio 拒绝、个人安装部分失败结果及工具状态字段。
- 未连接真实数据库或外部 MCP/远程技能服务，未执行真实安装。浏览器自动化连接超时，未完成页面视觉验证。

更新后重启后端使新控制器和内置同步入口生效，并重启或重新构建前端。
