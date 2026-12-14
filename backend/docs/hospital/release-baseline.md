# 医院平台发布基线

记录日期为 2026 年 11 月 25 日，对应[分阶段开发计划](../../../outputs/医院平台分阶段开发计划.md)准备期 0.1。本文记录工程基线，正式发布范围由发布负责人签认。

## 代码范围

已提交基线为 `83636de573cd9584f7f08ac7fb8d44fce3acab4f`，其中包含 `0a1b0919` 的智能体管理与定时任务迁移，以及 `83636de5` 的对话工作台。依赖版本以该提交的 `backend/uv.lock` 和 `frontend/web/pnpm-lock.yaml` 为准。

| 范围 | 发布边界 |
| --- | --- |
| 对话工作台 | 随已提交基线交付。前端入口 `/ai/agents/chat`，兼容原 `module_ai/chat/index` 菜单组件路径。后端接口位于 `/agents/chat-workspace`，流式执行及续跑通过 Worker 和 Redis，API、Worker 与前端按同一代码版本部署。 |
| 智能体定时任务 | 随已提交基线交付。`/ai/agents?tab=schedules` 负责管理，ARQ Worker 负责扫描计划、恢复投递和处理运行。定时任务表、触发快照和运行失败字段随 `20261118_scheduled_agents` 迁移。 |
| 医院组织与权限 | 当前工作区的独立候选，由医院迁移、`backend/app/plugin/module_hospital/`、公共会话身份修改 `backend/app/core/dependencies.py`、`backend/tests/test_hospital_foundation.py`、`frontend/web/src/views/module_hospital/` 和[模块文档](modules/README.md)组成。公共认证修改随医院候选复核，重点验证同名跨租户会话、存量会话和角色加载。候选应固定为独立提交后签认。 |

## Alembic 迁移顺序

从 `backend/` 使用 `alembic.ini`，实际迁移目录为 `app/alembic/versions/`。只读核查使用 `alembic history`、`alembic heads` 和目标库 `alembic current`。

1. `20261027_agent_runs` 建立项目、会话、消息和运行队列表。
2. `20261118_scheduled_agents` 建立定时配置与触发快照，为项目所有者增加复合唯一索引，并在 `agent_runs` 增加 `error_message`。这是已提交基线的唯一目标版本。
3. `20261123_hospital_foundation` 依赖第 2 步，建立医院组织与权限相关的九张表。它引用现有的 `platform_tenant`、`sys_dept` 和 `sys_user`。医院候选获批后再应用本步和[医院初始化](modules/foundation.md)。

发布时显式指定已批准的迁移版本。包含医院迁移文件的工作区中，`alembic upgrade head` 会执行到医院候选。若目标库此前通过应用启动时的 `create_all` 建表，先核对实际表结构、约束和 `alembic current`，避免已有表与迁移重复创建。新库需先具备平台基础表。医院降级会删除医院表，回退时以已验证的恢复点为准。

本次验证了迁移链及 PostgreSQL 方言的离线升级 SQL 生成。目标 PostgreSQL 上的升级、基础表前置条件和恢复在 0.2 联调验证。

对话工作台使用的 `agent_project_details` 目前由 ORM 模型声明，现有两条已提交迁移均未创建该表。应用初始化会通过 `create_all` 创建缺表。独立执行 Alembic 的发布流程需核实该表存在，并在 0.2 验证空库初始化和已有库升级两条路径。

## 测试基线

后端使用 Python 3.12.13、pytest 9.0.2，API 回归采用临时 SQLite 和模拟 Redis。前端使用 Node 20.19.0、npm 10.8.2 和现有本机依赖，在独立导出的提交目录和当前工作区分别运行。

| 验证 | 已提交基线 | 当前工作区 |
| --- | --- | --- |
| 后端 pytest | 331 通过，2 失败 | 332 通过，2 失败，含新增医院权限回归通过 |
| 前端 Vitest | 7 个文件、39 项通过 | 7 个文件、39 项通过 |
| 前端类型检查 | 干净导出初次报 `TS2304`，Vite 生成声明后通过 | 通过，工作区已有生成的声明 |
| 前端构建 | 初次 `npm run build` 在类型检查阶段中止，单独运行 `vite build` 通过 | `npm run build` 通过 |

两份代码均复现 `tests/test_api_module_common.py::TestHealth::test_health_ready` 和 `tests/test_main.py::test_check_readiness` 失败。`/health/ready` 返回 `503`，预期为 `200`。探针把整数依赖状态同字符串 `up`、`disabled` 比较。该问题属于既有基线，影响使用这个端点的运行就绪检查。

前端自动导入声明位于 `src/types/import/auto-imports.d.ts` 和 `src/types/import/components.d.ts`，Vite 会生成这两份文件。干净导出先执行一次 Vite 构建生成声明，再执行类型检查。Node 20.9.0 的 Vitest 还会因 ESM 加载报错，应使用项目要求的 Node 20.19.0 或受支持版本。

### 复现命令

在独立目录检出 `83636de573cd9584f7f08ac7fb8d44fce3acab4f`，按依赖锁文件安装依赖，再从对应项目目录执行。本次复测复用了本地环境，锁文件重装属于复现步骤。

```bash
# backend/
uv sync --locked
PYTEST_ADDOPTS='' .venv/bin/python -m pytest -q --tb=line
.venv/bin/alembic history
.venv/bin/alembic heads
DATABASE_TYPE=postgres .venv/bin/alembic upgrade 20261118_scheduled_agents --sql
# 仅在包含医院候选的工作区生成候选增量 SQL
DATABASE_TYPE=postgres .venv/bin/alembic upgrade 20261118_scheduled_agents:20261123_hospital_foundation --sql
```

```bash
# frontend/web/，Node 20.19.0
pnpm install --frozen-lockfile
pnpm test
pnpm exec vite build
pnpm type-check
```
