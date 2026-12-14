# 省标质控及口径版本

应用 Alembic 迁移 `20261208_hospital_std_govern` 后，可通过 `/hospital/integration/standard-governance-versions` 登记和查询冻结版本。登记使用原有院级 `integration:inventory_edit`，查询继承摸底台账的登记员及复核员权限。口径登记和查询还须能查看所引用的指标。

## 登记与查询

`POST /` 接受 `dataset_id`、`dataset_version_id`、`kind`、稳定编码 `code`、`version`、`change_kind`、`change_note`。可提供同数据集、同类型、同编码的历史版本 `previous_id`，并填写业务适用期 `data_from` 和 `data_until`。空白边界继承数据集适用期。变更分类沿用官方标准变化、解释补充、院内技术修正、源数据修订。同一版本只接受相同内容的重复登记。

| 类型 | 专有参数 | 冻结内容 |
| --- | --- | --- |
| `quality` | 可选 `allow_empty` 和 `rules`。每条规则含 `id`、表的 `table_key`、字段稳定标识 `field`、检查类型 `kind` 和相应参数 | 使用既有非空、唯一、值集和区间规则结构，固定目标字段、关联代码集版本、阈值及 Great Expectations 版本 |
| `caliber` | `metric_definition_id`、`metric_version_id`、`bindings`。每条绑定含指标输入名 `input`、目标 `table_key`、字段稳定标识 `field` | 固定已发布指标版本和公式，保留业务日期、去重键及登记的其他输入绑定 |

区间检查要求数值字段，值集类型须与目标字段一致。指标口径必须登记业务日期及全部去重输入。业务日期须绑到日期或时间字段。指标的计算表达、分子分母、纳排条件、统计窗口、维度和单位沿用已发布指标公式。归口人员可登记额外输入绑定供后续校验、试算和影响分析。

`GET /` 可按 `dataset_id`、`kind` 分页查询。使用 `GET /{version_id}` 获取完整版本、冻结内容及 SHA-256。口径沿用指标中心授权，无法查看指标的账号也无法从省标接口查看该指标的口径记录。绑定到曾发布的历史指标版本时保留原公式，新发布版本不会回写旧引用。

本步交付版本登记、查询及冻结校验。规则和口径在正式链路的联合发布、试算、审批和生效选择安排在后续开发。验收使用合成资料，院方正式数据集口径和规则待提供核对。[数据集及字段](integration-standard-datasets.md) · [指标版本](metrics.md)
