# 采集批次与水位

## 建立水位流

应用 Alembic 迁移 `20261202_hospital_watermark` 后，数据采集操作员可用已获只读授权的增量模板建立水位流。一个水位流固定租户、接口确认版本、模板版本、模板摘要和字段范围。同一版本重复登记相同信息会返回原水位流。模板或字段范围变化时，使用新版本登记，经核对后填写新起点。

水位由 UTC 变更时间和稳定的事件 ID 组成。同一时间戳内使用事件 ID 排序。起始水位需附已完成导入或院方确认起点的凭据编号，每批上界需附源端已封闭区间的凭据编号。须由源系统保证已确认区间内没有迟到提交或重复游标。平台保存凭据引用，真实源的封闭语义由接口归口部门和运维人员核对。[采集模板配置](integration-collector.md)

## 运行批次

接口前缀为 `/hospital/integration/collection-streams`，沿用 `integration:collector_run` 权限。

| 请求 | 用途 |
| --- | --- |
| `POST /` | 以 `interface_id`、`template`、`fields`、`baseline` 和 `baseline_evidence` 登记水位流 |
| `GET /`、`GET /{stream_id}` | 查询水位流、固定起点和当前已提交水位 |
| `POST /{stream_id}/batches` | 传入 `request_key`、`upper` 和 `upper_evidence` 派发批次，下界由平台取当前已提交水位 |
| `GET /{stream_id}/batches` | 分页查询冻结的上下界、关联运行、行数、结论和暂存表引用 |

游标的请求示例为 `{"changed_at": "2026-12-02T02:00:00+08:00", "event_id": 200}`。下界排除、上界包含，且上界须大于下界并不晚于当前时间。用批次返回的 `run_id` 调用既有 `/hospital/integration/collector-runs/{run_id}/sync` 和 `/cancel`。相同请求编号和条件返回原批次，即使水位已推进。批次和采集运行在同一事务中登记，之后才提交引擎。

| 批次结论 | 水位处理 |
| --- | --- |
| `committed` | 引擎确认成功，源端读取和暂存写入行数一致且低于上限，事务内提交上界。已确认的空区间也可推进 |
| `open` | 运行未结束、引擎状态未确认、计数未齐或重跑等待对账，保留当前水位 |
| `read_limit` | 刚好达到读取上限时可能仍有数据，保留当前水位。可缩小上界另发批次，或按只读授权流程调整上限 |
| `count_mismatch`、`failed`、`canceled` | 两侧计数不一致、失败或取消，保留当前水位 |
| `superseded` | 提交时发现当前水位与冻结下界不一致，保留已提交水位 |

批次完成与水位推进使用同一事务。日志记录结论、上下界、行数和操作账号。暂存表引用仅在批次提交成功后通过批次和采集结果接口返回。普通 CollectorAdapter 运行仍可单独联调，水位流只接收其自身预先登记的批次。历史采集运行不推算成已提交水位。已提交批次可进入质控，指标消费时需核对放行结果。[QualityAdapter 批次质控](integration-quality.md)

对已结束的批次，可按原区间重跑并对账。历史批次维持原结果，失败区间只在冻结下界仍连续、暂存对账通过时提交恢复结果。[采集重跑与对账](integration-replay.md)

## 验收

SQLite 和隔离 PostgreSQL 用模拟引擎响应验证了相同时间戳下的事件 ID 边界、缺失计数、读取上限、两侧计数差异、失败取消、空批次、模板版本变化和跨租户隔离。PostgreSQL 额外验证同请求并发提交、并发同步只推进一次、空表迁移往返及有记录时的降级保护。真实 SeaTunnel 用独立 PostgreSQL 容器另行核对了合成样本的源读和暂存写入计数，已完成的空区间两侧均返回零。实际院方源端封闭边界、晚到数据以及生产链路仍待联调。[接口回归](../../../tests/test_hospital_collector.py) · [真实引擎复现](../../../tests/hospital_engine_poc/collector_rest.py)
