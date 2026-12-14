# 省标发布组合变更审批

应用迁移 `20261208_hospital_std_review` 后刷新医院角色目录。「数据接入摸底登记员」沿用 `integration:inventory_edit` 提交或撤回组合。「省标发布组合复核员」使用 `integration:release_review` 退回或批准。查阅及审批均继承组合中全部指标的现行访问权限。登记人和当前提交人须回避复核。

## 操作接口

在 `/hospital/integration/standard-release-bundles` 下操作。

| 接口 | 用途 |
| --- | --- |
| `GET /?status=pending_review` | 查询可查阅的待审组合，也可按数据集和报送范围筛选 |
| `GET /{bundle_id}` | 查看组合、内容摘要、状态、办理修订号和当前提交人 |
| `POST /{bundle_id}/review-actions` | 提交、撤回、退回或批准 |
| `GET /{bundle_id}/review-history` | 按修订号倒序查看办理记录 |

动作请求提供 `action`、页面读取到的 `revision`、`bundle_sha256`、办理原因 `reason`，可附 `evidence_ref`。通过请求头 `Idempotency-Key` 标识重试。相同办理人、组合、请求编号和内容重复提交时返回原办理记录。同编号异参、旧修订号或摘要不符返回冲突。

| 动作 | 允许状态 | 办理结果 |
| --- | --- | --- |
| `submit` | 草稿或退回 | 进入待复核，登记当前提交人 |
| `withdraw` | 待复核 | 由当前提交人撤回到草稿 |
| `return` | 待复核 | 由独立复核人退回，保留原因及凭据编号 |
| `approve` | 待复核 | 由独立复核人批准，保留摘要和办理依据 |

组合内容在登记时冻结。退回后可以补充办理说明并重新提交同一快照。修改组件、适用期或冻结内容时，登记新版本并关联前版。批准状态只表示审批决定已经记录，正式发布和生效由后续步骤办理。

状态变化及审批历史在同一事务落库。历史记录保留前后状态、办理人、发生时间、修订号、组合摘要、原因和凭据编号。隔离 PostgreSQL 使用合成资料验证了职责分离、撤回、退回重提、并发决定只成功一次、幂等重试、权限和迁移保护。[发布组合](integration-standard-release.md)
