# 省标代码集

应用 Alembic 迁移 `20261208_hospital_std_codeset`。使用院级 `integration:inventory_edit` 登记目录及版本。登记员和复核员均可查询。来源须指向本院已确认的省级报送资料及其对应修订。[资料台账](integration-inventory.md)

## 目录与版本

接口前缀为 `/hospital/integration/standard-code-sets`。

| 接口 | 用途 |
| --- | --- |
| `GET /`、`POST /` | 分页查询目录或用 `code`、`title` 登记代码集 |
| `GET /{code_set_id}/versions` | 分页查询版本和历史关联 |
| `POST /{code_set_id}/versions` | 提供 `version`、`source_id`、`source_revision`、`change_note` 和 `entries`。可填写同代码集的 `previous_id` 及业务适用期 |
| `GET /{code_set_id}/versions/{version_id}` | 读取指定版本的来源快照、SHA-256 和编码条数 |
| `GET /{code_set_id}/versions/{version_id}/entries` | 分页查询编码，支持按编码与标题搜索 |
| `GET /{code_set_id}/versions/{version_id}/validate` | 以字符串 `code` 和 ISO 日期 `on` 核验指定版本的值域 |

条目登记字符串 `code`、`title`、可选的 `meaning`、可选的 `data_from` 和 `data_until`，以及 `active` 或 `retired` 状态。编码精确匹配，前导零和大小写保留。校验需同时符合版本和条目的日期范围，起止日均包含。返回有效、未知、超期或停用的原因。官方发布和生效信息另行保存在冻结来源中。

版本提交后冻结。相同内容按不同条目顺序重提也返回原版本。含义变化、增项和停用通过新版本记录，历史值仍可按原版查询。

## 数据集字段引用

在字段定义中填写 `code_set_version_id`，数据集版本随之冻结该版本的编号和 SHA-256。字符字段的声明长度须容纳代码集中的编码。整数型编码字段只接受可无损表示为整数的规范十进制文本，含前导零的编码可用字符字段登记。字段以引用的具体版本查询，后续代码集版本登记后，历史字段仍关联原版。本地验收采用合成资料，正式代码集需经院方核对。[数据集及字段](integration-standard-datasets.md)
