# 历史档案分批迁移与核对

迁移工具保留源档案编号、源版本编号、版本顺序与目标档案映射。原件进入现有私有存储、校对、独立审核和发布流程。档案部门确认抽样范围和迁移清单，执行人使用本院现行档案编辑授权，审核人与提交人按档案流程分离。

## 清单格式

清单使用 UTF-8 JSON。一个批次最多 1,000 个版本。每件档案填写完整版本链，`versions` 按从旧到新排序。标有 `sample` 的档案先执行，抽样合计 1 至 25 个版本。源系统、批次、档案编号及版本编号沿用院方清册中的稳定标识。

以下示例包含一个样本版本。目录、分类、归属科室、院区及账号编号使用目标医院租户内的值。原件大小和 SHA-256 用院方清册中的值替换。

```json
{
  "source": "legacy-vault",
  "batch": "archive-2026-01",
  "documents": [
    {
      "key": "A-2014-42",
      "sample": true,
      "versions": [
        {
          "revision": "2014a",
          "path": "2014/A-42.txt",
          "original": {
            "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
            "byte_size": 512,
            "media_type": "text/plain"
          },
          "metadata": {
            "title": "历史质量管理制度",
            "directory_id": 3,
            "category_id": 8,
            "owner_dept_id": 21,
            "campus_ids": [1],
            "classification": 1,
            "document_number": "档2014-42",
            "formed_on": "2014-03-20"
          },
          "expect_text": true,
          "access": [
            {"user_id": 203, "allow": ["view", "search", "preview"]},
            {"user_id": 410, "allow": []}
          ]
        }
      ]
    }
  ]
}
```

档案元数据也可填写有效期、责任人、纸本位置、保管年限或永久保管标记。权限核对按清单中的代表账号检查，其 `allow` 列表明确允许的查看、检索、预览、下载和打印操作。每个版本应包含有权限与无权限的本院样本账号。实际角色、组织授权及个人授权需要按院方矩阵预先配置。若初次查看或预览与清单不符，工具停止登记原件。发布操作会再次核对全部代表权限。

## 执行顺序

先将开发环境或已批准的目标环境升级至 `20261201_hospital_archive_import`。从 `backend/` 执行命令，使用该环境既有的数据库及私有对象存储配置。源目录由院方提供，只读使用。命令输出 JSON 可作为迁移核对记录，由院方按清册同级权限留存。

```bash
.venv/bin/python -m app.plugin.module_hospital.archive.migration \
  --tenant HOSPITAL --operator-id 203 --manifest /controlled/inventory.json \
  check --source-dir /controlled/legacy --phase all

.venv/bin/python -m app.plugin.module_hospital.archive.migration \
  --tenant HOSPITAL --operator-id 203 --manifest /controlled/inventory.json \
  stage --source-dir /controlled/legacy --phase sample --limit 10

.venv/bin/python -m app.plugin.module_hospital.archive.migration \
  --tenant HOSPITAL --operator-id 203 --manifest /controlled/inventory.json \
  verify --phase sample

.venv/bin/python -m app.plugin.module_hospital.archive.migration \
  --tenant HOSPITAL --operator-id 203 --manifest /controlled/inventory.json \
  stage --source-dir /controlled/legacy --phase bulk --limit 20

.venv/bin/python -m app.plugin.module_hospital.archive.migration \
  --tenant HOSPITAL --operator-id 203 --manifest /controlled/inventory.json \
  verify --phase all
```

`check` 检查源路径、格式、原件哈希和目标归属映射，无需写入档案。抽样或批量登记后，通过档案工作台按输出的档案及版本编号办理校对、审核和发布。同一档案发布上一版后可继续登记下一版。未发布或索引尚未就绪的条目在核对报告显示为待处理。样本全部通过后，工具允许继续批量登记。

登记会锁定批次清单和执行账号。存储失败后可使用原账号及原清单重试，已登记的原件和版本映射会复用。同一来源的各批次使用独立档案编号集合。同一套历史档案的完整版本链留在同一清单。

`verify` 对照清单与迁移台账数量，回读目标原件重新计算哈希，并核对元数据、实际院区归属、版本链、代表账号的权限及正式版指针。正文索引按已批准的校对快照重算并比对 SQL 分块。启用 Milvus 时还核对投影同步状态。对仅有元数据的格式，可在清单设置 `expect_text: false`。档案存在差异或仍在办理时，核对命令返回非零退出码，并列出对应源版本和问题。
