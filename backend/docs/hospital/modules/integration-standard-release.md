# 省标发布组合

应用 Alembic 迁移 `20261208_hospital_std_bundle`。登记沿用 `integration:inventory_edit` 权限。查询须有本院数据接入登记或复核权限，并能查看组合涉及的全部指标。

## 登记和查询

| 接口 | 用途 |
| --- | --- |
| `POST /hospital/integration/standard-release-bundles` | 校验组件并冻结组合草稿 |
| `GET /hospital/integration/standard-release-bundles` | 分页查询，可按 `dataset_id` 和 `scope_code` 筛选 |
| `GET /hospital/integration/standard-release-bundles/{bundle_id}` | 读取完整组件清单、历史关联、适用期和 SHA-256 |

登记字段包括 `dataset_id`、`dataset_version_id`、报送范围编码 `scope_code`、组合编码 `code`、`version`、`change_kind`、`change_note`、`environment_ref`，以及 `mapping_ids`、`quality_ids`、`caliber_ids`。可填写院内接收时间 `received_at`、业务数据适用期 `data_from` 和 `data_until`，以及同数据集、范围和组合编号的前版 `previous_id`。

组合以 `draft` 状态登记，内容冻结。同范围、同编号和同版本的相同请求重复提交时，返回原组合。登记后可提交变更审批，正式发布及生效由后续流程办理。[变更审批](integration-standard-review.md)

## 组件一致性

映射、质控和口径均须采用同一数据集版本及摘要。质控及口径涉及的表都要有映射。同一源接口和目标表使用一套映射，同一质控编码和同一指标各使用一个版本。引用代码集从所选组件的冻结字段中取得，并与数据集固定的版本及摘要核对。

业务数据适用期取数据集、质控、口径及所引用代码集适用期的交集。显式指定的适用期须落在交集内。官方发布、生效及文件来源沿用数据集和代码集快照，院内接收时间独立保存。清单保存各组件版本及摘要、映射使用的源接口修订、质控引擎版本、口径引用的指标版本，以及登记的执行环境编号。

隔离验收采用合成资料，覆盖并发登记、混用版本拦截、权限、适用期和历史清单读取。院方正式组件与正式环境仍待联调。[质控及口径版本](integration-standard-governance.md)
