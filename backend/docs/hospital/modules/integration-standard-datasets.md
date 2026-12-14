# 省标数据集及字段

应用 Alembic 迁移 `20261208_hospital_std_dataset`。登记复用院级 `integration:inventory_edit` 权限，登记员和复核员均可查询本院目录及版本。先在数据接入摸底确认省级报送资料，再用其记录 ID 和当前修订号登记数据集版本。[资料登记](integration-inventory.md)

接口前缀为 `/hospital/integration/standard-datasets`。`GET /` 分页列出目录，`POST /` 接受 `code`、`title`。通过 `GET /{dataset_id}/versions` 查询历史版本列表，并通过 `GET /{dataset_id}/versions/{version_id}` 读取完整字段字典、资料快照及 SHA-256。

`POST /{dataset_id}/versions` 接受 `version`、可选的同数据集 `previous_id`、`source_id`、`source_revision`、`change_kind`、`change_note`、可选的数据适用起止日期 `data_from`、`data_until`，以及 `tables`。变更类型包括官方标准变化、解释补充、院内技术修正和源数据修订。

每张表填写稳定标识 `key`、技术名称 `name`、`title`、粒度 `grain`、字段列表 `fields` 和可选的 `primary_key`。字段填写稳定标识、技术名称、标题、含义、类型和必填属性。字符长度、小数精度与标度及计量单位可按原文填写。主键按顺序引用本表必填字段的稳定标识。字段重命名时可沿用原稳定标识，便于后续对齐。

编码字段可通过 `code_set_version_id` 引用指定的代码集版本。数据集版本一并冻结被引用代码集的版本和摘要。[省标代码集](integration-standard-codesets.md)

版本登记立即冻结字段表和来源的确认快照，保存官方来源、原件摘要、发布日期及官方生效区间。数据适用期单独保存。同版本按相同内容重提返回原记录，变更内容须登记新版本。院内发布组合、审批及按期间选择生效版由后续步骤处理。项目中的山东评审参考表仍按评审资料登记。正式省标字段字典需由院方提供并确认。

隔离测试使用合成报送资料，覆盖来源范围校验、主键验证、并发登记、跨院隔离、字段重命名沿用标识，以及来源重开后按原样读取历史版本。
