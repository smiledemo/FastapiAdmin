# QualityAdapter 批次质控

## 部署与配置

应用 Alembic 迁移 `20261205_hospital_quality`，按医院初始化流程刷新角色目录，为操作账号分配「数据质控操作员」角色。对应权限为 `integration:quality_run`。质控适配器使用 Great Expectations Core 1.9.3。用 Python 3.12 创建独立环境，由 `backend/tests/hospital_engine_poc/requirements.txt` 安装锁定依赖，并将环境的 Python 绝对路径配置为 `HOSPITAL_QUALITY_PYTHON`。

继续使用 `HOSPITAL_COLLECTOR_CONFIG_FILE` 确认采集模板及暂存连接。优先使用水位流已发布的平台规则。仍在使用部署文件的水位流，可通过 `HOSPITAL_QUALITY_CONFIG_FILE` 指定权限为 `0600` 或 `0400` 的规则文件。文件中每个租户、接口确认版本和采集模板版本对应一套现行规则。规则内容变化时发布新的 `rules_version`。

```json
{
  "profiles": [{
    "tenant_id": 2,
    "interface_id": 10,
    "template": "VISIT-EVENTS",
    "template_version": "v1",
    "source_revision": 2,
    "rules_version": "VISITS-Q1",
    "allow_empty": false,
    "rules": [
      {"id": "CODE-REQUIRED", "field": "masked_code", "kind": "not_null", "max_unexpected": 0},
      {"id": "CODE-SET", "field": "masked_code", "kind": "in_set", "values": ["A", "B"], "max_unexpected": 0},
      {"id": "EVENT-UNIQUE", "field": "event_id", "kind": "unique", "max_unexpected": 0},
      {"id": "EVENT-RANGE", "field": "event_id", "kind": "between", "minimum": 1, "max_unexpected": 0}
    ]
  }]
}
```

规则字段必须来自原采集批次。支持非空、唯一、值集和含边界的数值区间。每条规则用 `max_unexpected` 定义可接受的异常行数。值集、唯一和区间检查沿用 GX 的空值语义，必填字段需单设非空规则。默认空批次无法放行，明确配置 `allow_empty` 后才可通过空批次。

## 接口与记录

前缀为 `/hospital/integration/quality/batches/{batch_id}/runs`。

| 请求 | 用途 |
| --- | --- |
| `POST /` | 传入 `request_key` 和 `rules_version`，执行已提交批次质控。同一批次、请求编号和版本返回原结果 |
| `GET /`、`GET /{quality_id}` | 查询历史记录和各规则的检查行数、异常行数、阈值及是否通过 |
| `GET /{quality_id}/release` | 针对该运行重新确认当前规则及暂存快照。通过时返回 `eligible=true` 和暂存表引用 |

运行结果保留批次关联、规则快照及摘要、原始暂存摘要、GX 版本、状态和操作审计。状态为 `passed`、`rejected` 或 `error`。引擎错误、快照异常、未达阈值、内容变化或现行规则变化均会阻止放行。暂存数据只读校验游标和行数，规则所需字段通过独立进程在内存中处理，输入行数据上限为 12 MiB。运行汇总返回计数、摘要和受控诊断码。规则发布及逐行异常通过授权接口办理。[规则和异常明细](integration-quality-rules.md)

`require_quality_release` 提供给后续计算入口使用，要求选定质控运行与租户、批次、有效规则摘要及当前快照摘要同时一致。正式指标计算接入该门禁时，应以同一份校验通过的快照为输入。

## 验收

隔离 PostgreSQL 验证并发幂等、跨院访问拦截、规则版本冲突、空批次和异常批次拦截、快照变化后拒绝放行及迁移保护。真实 SeaTunnel 和 PostgreSQL 落地合成数据后，由独立 GX Core 进程检查四类规则，核对出现一条不合规编码及空批次计数为零。可用既有 `collector_rest.py` 复现，并附加 `--quality-python /path/to/venv/bin/python`。真实规则及正式指标链路仍待院方联调。[API 回归](../../../tests/test_hospital_collector.py) · [真实引擎复现](../../../tests/hospital_engine_poc/collector_rest.py)
