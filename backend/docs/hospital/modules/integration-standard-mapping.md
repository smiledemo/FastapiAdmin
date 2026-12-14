# 省标映射转换

应用迁移 `20261208_hospital_std_mapping` 后，数据接入登记员使用 `integration:inventory_edit` 冻结映射及试转，登记员和复核员均可查询。映射登记须引用本院已确认的源接口及当前修订，并明确目标数据集版本和表的稳定标识。目标字段按稳定标识登记，源字段按确认清单中的名称填写。目标字段绑定代码集时，沿用目标数据集记录的代码集版本及摘要。

## 接口

| 接口 | 用途 |
| --- | --- |
| `GET /hospital/integration/standard-mappings` | 分页查询，可按 `dataset_id` 筛选 |
| `POST /hospital/integration/standard-mappings` | 冻结一个映射版本，可通过 `previous_id` 关联同一源接口、目标数据集和表的旧版 |
| `GET /hospital/integration/standard-mappings/{version_id}` | 查询来源、目标字段、代码集和规则的冻结快照及摘要 |
| `POST /hospital/integration/standard-mappings/{version_id}/preview` | 提供业务日期 `on` 和合成样本 `rows`，按指定版本试转 |

登记提供 `version`、`source_id`、`source_revision`、`dataset_id`、`dataset_version_id`、`table_key`、`change_note` 和 `rules`。同一版本按相同内容重提会返回原记录。字段规则和编码映射的提交顺序不影响摘要，`coalesce` 的源字段取值顺序参与摘要。每个目标字段最多一条规则，必填字段须全部覆盖。

| 规则 | 参数与行为 |
| --- | --- |
| `copy` | 一个 `sources` 字段，按目标类型校验 |
| `cast` | 一个 `sources` 字段，用声明的目标类型转换及校验 |
| `trim` | 一个字符源字段，去除两端空白 |
| `coalesce` | 按 `sources` 顺序取首个非空值 |
| `constant` | 填写与目标类型相符的 `value` |
| `code_map` | 一个 `sources` 字段及 `codes` 列表。条目包含 `source` 和 `target`，目标编码须属于冻结的代码集 |

试转输出使用目标字段名称。小数用字符串保留精度，超出精度或标度返回异常。带时区的时间统一输出 UTC。代码按业务日期检查版本、适用期和停用状态。每次可提交 100 条合成样本，返回转换成功行及失败行的行号、字段标识和原因码。通过字段校验的行如果出现同一目标主键，会全部拦截。样本不写入数据库。

历史版本可使用原冻结来源和规则复现试转，源接口重开及目标字段重命名不改变旧版结果。本次验收使用合成样本，正式批次调度、跨表关联及报送落库随发布组合和正式链路处理。[省标代码集](integration-standard-codesets.md)
