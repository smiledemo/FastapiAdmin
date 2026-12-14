# 省标补报与更正

在医院工作台「省标报送批次」打开已登记实际提交的批次，点击「发起补报或更正」。选择办理类型，填写同业务范围的中间库批次编号、办理依据和原因，并上传本次原件。登记后打开新批次，沿用报送原件核验、独立复核、实际提交登记和两级回执流程。

## 接口与留痕

- `POST /integration/standard-submissions/{batch_id}/amendments` 接收 `warehouse_id`、`amendment_kind`（`supplement` 或 `correction`）、`amendment_evidence`、`reason`、`package_name`、`package_sha256` 和 `package_size`。使用 `Idempotency-Key` 重试登记。
- `PUT /integration/standard-submissions/{id}/package` 上传新批次的原件。同一文件可在中断后继续上传。
- 批次详情展示直接前序、后续批次及各自办理状态。新批次保存链根、办理依据和原因。原批次、原件和各级回执独立留存，可从各自详情查询。
- 允许为同一前序准备多个草稿。实际提交只能登记一个后继，后续补报或更正从该后继发起。

## 范围与验收

新批次沿用原机构和通道，按数据集、执行范围、业务日期、目标表及粒度校验中间库来源。前序和新批次各自保留执行时的生效选择、固定映射和摘要，同一业务日期可使用适用该日期的新版本。

当前采用人工登记实际提交和省端回执。同一通道内的外部提交编号沿用报送流程的唯一性约束。正式省端协议、回执样例及省端如何应用补报和更正仍待联调。

数据库迁移为 `20261210_hospital_amendment`，依赖 `20261210_hospital_remediation`。已有补报更正记录的数据库会拒绝移除此迁移。
