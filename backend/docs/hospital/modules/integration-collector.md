# CollectorAdapter 采集适配器

## 部署

应用数据库升级到 Alembic `20261202_hospital_collector` 后，按医院组织初始化流程刷新角色目录，授予指定账号「数据采集操作员」角色，操作码为 `integration:collector_run`。SeaTunnel 使用 PoC 已验证的 Zeta 2.3.12、JDBC 连接器 2.3.12 和 PostgreSQL JDBC 42.7.8。启用独立的 Zeta HTTP 服务，部署环境通过受信任的 HTTPS 入口访问，HTTP 仅允许本机环回联调。单设暂存数据库，预建暂存 schema 并将其建表及写入权限分配给暂存账号。源账号由源库管理员授予已批准视图或字段的查询权限。[引擎与驱动依据](integration-engine-poc.md)

将模板和凭据挂载到服务进程可读的配置文件，文件权限使用 `0600` 或 `0400`，通过 `HOSPITAL_COLLECTOR_CONFIG_FILE` 指定路径。模板按租户、接口及模板编号匹配，同时绑定已确认的接口版本、读取对象编号、凭据别名和网络隔离凭据。登记运行时检查最短运行间隔及同接口未完成运行，派发前复核授权、服务窗口和字段范围。引擎仅接收白名单模板生成的 SQL。接口请求和平台数据库保存运行参数及审计元数据，源与暂存凭据从挂载文件读取。

配置示例中的密码是联调占位值。生产 JDBC 必须通过证书及主机名验证。暂存及源账号、数据库网络边界、引擎访问日志由院方分别管理。运行保留引擎标识、模板版本和去除密码后的模板摘要，配置切换时保留旧版本以便定位历史结果。

```json
{
  "endpoint": "http://127.0.0.1:18880",
  "engine_ref": "zeta-fixture",
  "bindings": [{
    "tenant_id": 2,
    "interface_id": 10,
    "source_revision": 2,
    "template": "VISIT-EVENTS",
    "version": "v1",
    "target_ref": "VIEW-VISITS",
    "credential_ref": "cred:fixture-reader",
    "network_ref": "NET-FIXTURE",
    "source": {"host": "127.0.0.1", "port": 15421, "database": "postgres", "user": "reader", "password": "source-fixture-only"},
    "source_schema": "source_data",
    "source_table": "visit_events",
    "staging": {"host": "127.0.0.1", "port": 15422, "database": "postgres", "user": "writer", "password": "stage-fixture-only"},
    "staging_schema": "staging",
    "columns": ["event_id", "changed_at", "masked_code"],
    "order_by": ["event_id"],
    "watermark": ["changed_at", "event_id"],
    "service_window": "每日 02:00 至 03:00",
    "timezone": "Asia/Shanghai",
    "window_start": "02:00",
    "window_end": "03:00"
  }]
}
```

启用引擎 Basic Auth 时，在配置文件顶层填写配对的 `basic_user` 和 `basic_password`。配置中的服务窗口描述须与授权记录一致，模板结构化时段以院方核查为准。起止相同表示全天，跨午夜窗口支持次日结束。增量模板水位列需要源端提供 `timestamptz` 和稳定的 `bigint` 事件号。同一个模板配置的排序字段应形成稳定顺序。省略模板 `watermark` 即进行全量读取，两种模式均执行授权行数上限。

## 接口

前缀为 `/hospital/integration/collector-runs`。通过有「数据采集操作员」角色的账号调用。

| 请求 | 行为 |
| --- | --- |
| `POST /` | 保存运行编号、模板版本及授权，再向 Zeta 提交一次。同一租户同一 `request_key` 和请求范围返回原运行 |
| `GET /`、`GET /{id}` | 返回分页清单、运行号、外部作业编号和最近同步状态 |
| `POST /{id}/sync` | 以原外部作业编号查询 Zeta，保存确认到的状态。提交响应丢失进入待确认，运营人员用此接口核对 |
| `POST /{id}/cancel` | 先读取外部状态，再申请取消队列中或运行中的任务。后续同步确认已取消 |
| `GET /{id}/result` | 返回成功的暂存表引用、引擎写入行数、输入边界和日志关联号。达到读取上限时返回 `at_read_limit=true` |

```json
{
  "interface_id": 10,
  "request_key": "visits-20261202-01",
  "template": "VISIT-EVENTS",
  "fields": ["event_id", "changed_at", "masked_code"],
  "lower": {"changed_at": "2026-12-02T00:00:00+08:00", "event_id": 100},
  "upper": {"changed_at": "2026-12-02T01:00:00+08:00", "event_id": 200}
}
```

下界排除、上界包含，时间规范为 UTC。模板生成单并行只读查询，设置 JDBC 语句及连接超时，并按稳定顺序施加 SQL 行数上限。每次运行独占一个暂存表。暂存引用仅在确认成功且取得行数后返回，达到上限的结果仍可能存在后续数据。日志接口返回 `seatunnel:<外部作业编号>`，由运维人员到引擎查阅原始日志。

目前由调用方显式触发同步。引擎不可达或查不到作业时，待确认记录会阻止同接口提交新的运行，便于先核对外部执行历史。撤销授权会拦截后续发起的任务，已经提交给 Zeta 的作业通过取消入口处理。需要连续增量采集时，从水位流登记并派发批次，由平台在同步成功时校验计数并提交水位。[采集批次与水位](integration-watermark.md)

## 验收复现

- 在 `backend` 执行 `pytest -q tests/test_hospital_integration_inventory.py tests/test_hospital_read_authorization.py tests/test_hospital_collector.py`。设置 `HOSPITAL_INVENTORY_TEST_DATABASE_URL` 指向已迁移的隔离 PostgreSQL 时包含同请求并发提交。测试覆盖提交响应丢失后按原作业编号恢复、取消、范围限制及跨租户拦截。[适配器接口测试](../../../tests/test_hospital_collector.py)
- 按 PoC 取得带校验的固定发行包及两个 JAR，并安装 PoC 依赖。从仓库根目录用可访问 FastAPI 后端依赖及 PoC 依赖的 Python 执行 `PYTHONPATH=backend python backend/tests/hospital_engine_poc/collector_rest.py --archive /path/seatunnel.tgz --output /path/new-result`。脚本创建两套临时 PostgreSQL 容器及一个本地 Zeta REST 实例，核对全量、增量和行数上限的暂存结果，并通过真实引擎取消一条慢查询任务。[真实引擎复现脚本](../../../tests/hospital_engine_poc/collector_rest.py)
