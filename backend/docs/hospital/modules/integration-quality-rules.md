# 质控规则和异常明细

应用迁移 `20261205_hospital_quality_rules` 后，刷新医院角色目录。数据质控规则管理员使用 `integration:quality_rules` 登记和发布。质控异常复核人同时具备质控运行权限及 `integration:quality_findings`，可查询异常明细。质控操作员可查询运行汇总及已发布规则。

## 登记与发布

规则版本按已登记的采集水位流管理，字段须来自该流冻结的字段范围。支持非空、唯一、值集和数值区间，阈值为各规则允许的异常行数。规则内容变化时使用新的版本号。发布要求提交登记时返回的内容摘要。新版本生效时，上一版本转为历史版本，历史运行保存原规则和阈值。已使用的旧配置版本可以按相同内容登记，版本号与内容冲突时须另建版本。

| 接口 | 用途 |
| --- | --- |
| `GET /hospital/integration/quality/streams/{stream_id}/rules` | 分页查询规则版本。草稿仅供规则管理员查看 |
| `POST /hospital/integration/quality/streams/{stream_id}/rules` | 提供 `version`、可选 `allow_empty` 及 `rules`，登记完整版本 |
| `POST /hospital/integration/quality/streams/{stream_id}/rules/{rule_set_id}/publish` | 提供 `profile_hash`，发布规则版本 |

水位流已发布平台规则时，质控执行及放行使用该规则。尚无平台规则的水位流可继续使用原部署配置。新增版本发布后，旧版本运行仍可查询，当前放行需按现行规则执行。[质控执行接口与规则结构](integration-quality.md)

## 查询异常

通过 `GET /hospital/integration/quality/batches/{batch_id}/runs/{quality_id}/findings?rule_id=CODE-SET&offset=0` 查询。每页最多 50 条，响应包含总数及是否还有下一页。每条记录返回稳定异常标识、批次、质控运行、规则版本、规则编号、UTC 变更时间及事件 ID。事件 ID 以字符串返回，以保留大整数精度。

同一批次及同一规则版本重跑时，同一游标生成相同异常标识。每次运行仍独立保留。异常数在阈值内时，明细仍可查询。暂存业务字段及异常值留在源数据链路。列表与审计仅使用定位元数据，规则发布和明细查阅均有审计。旧运行保留汇总，可用当前规则重新质控生成逐行明细。

## 验收

隔离 PostgreSQL 验证了并发发布、规则版本替换、越权拦截、同一异常跨运行标识一致、历史明细保持以及迁移回退保护。真实 SeaTunnel 和 Great Expectations Core 用合成数据核对了异常位置和暂存游标的映射。院方实际规则和异常处理仍待联调。[API 回归](../../../tests/test_hospital_collector.py) · [真实引擎复现](../../../tests/hospital_engine_poc/collector_rest.py)
