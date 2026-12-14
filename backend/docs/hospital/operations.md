# 医院平台容量、告警、升级与恢复

## 执行范围

在独立环境复测后，由院方信息部门确定投入使用的数据量、并发及吞吐，业务部门确认检索结果和授权，运维确认发布窗口、可用性、RPO、RTO 及告警责任人。普通检索沿用计划建议的 HTTP P95 3 秒门槛，可在签认后调整。AI 调用耗时单独观察。

## 运维监控

API 和 Worker 配置同一个 `HOSPITAL_OPS_TOKEN` 后启用运维采集。该值使用独立密钥，至少 32 个字符。监控端通过请求头 `Authorization: Bearer <token>` 访问 `/hospital/operations/metrics`，经网关时加上实际 API 前缀。由部署侧限制访问网络及采集身份。凭证按部署的秘密管理方式挂载，参考 [Prometheus 配置](../../../docker/hospital-monitoring/prometheus.example.yml)。

| 指标 | 用途 | 首接岗位 |
| --- | --- | --- |
| `hospital_dependency_up` | 数据库及队列表读取、Redis 连接、私有档案桶检查 | 平台运维 |
| `hospital_worker_up` | 指标、会议决议、识别、转写、档案工作流及索引等后台进程的过期心跳 | 平台运维 |
| `hospital_queue_*` | 队列数量、最旧记录等待时长、过期租约及近 15 分钟失败数 | 平台运维 |
| `hospital_index_projection_*` | 启用 Milvus 投影时的待同步数及同步错误 | 检索运维 |
| `hospital_operation_duration_seconds` | 档案检索服务耗时及条款问答、会议摘要模型调用结果 | 平台运维、模型服务责任人 |

保护凭据失效会导致 Prometheus 采集失败。依赖故障时，授权采集端点仍返回可用指标。Worker 每 10 秒更新活跃循环，停机后约 35 秒转为不可用。指标不包含租户、资源、用户、问题或模型响应内容。多进程部署按实际实例采集进程内耗时指标。端到端检索耗时和权限反例以压测输出为准。

ARQ 采用独立 `REDIS_URL` 时，采集端额外报告 `worker_redis` 依赖，并从该 Redis 读取 Worker 心跳。

加载告警规则，将 `platform`、`model` 和 `data` 路由到院方签认的值班渠道。依赖、Worker 和采集失效先核对同一时间段的部署版本及依赖连接。队列告警核对待办量、租约及失败原因后执行原模块的安全重试。模型失败时继续提供普通档案检索与材料调阅。实际告警渠道和交接人由院方配置。[告警规则](../../../docker/hospital-monitoring/hospital-alerts.yml)

```bash
cd docker/hospital-monitoring
promtool test rules hospital-alerts.test.yml
```

### 数据采集、质控和水位告警

指标汇总当前在用医院租户。Prometheus 只采集计数、时长和固定结果分类，同库多个 API 实例报告相同数据时，告警按最大值判断。

| 指标 | 值班动作 |
| --- | --- |
| `hospital_collection_active`、`hospital_collection_unknown`、`hospital_collection_oldest_active_seconds` | 在工作台找到待确认或长期未完成的运行，按原外部作业编号查引擎，并在平台执行状态同步。当前示例在待确认持续 2 分钟，或最老未结束作业超过 900 秒并持续 2 分钟时告警。 |
| `hospital_collection_failures_15m` | 近 15 分钟采集失败至少 3 次时检查源授权、引擎、日志和暂存结果。核实外部作业已终止后，从原批次办理重跑对账。 |
| `hospital_collection_watermark_blocks_15m` | 依 `outcome` 区分触及行数上限、源和暂存计数不符、水位竞争及暂存快照无效。核对上界、原批次和已提交水位，沿用重跑对账流程。 |
| `hospital_collection_quality_results_15m` | `error` 触发执行失败告警，由数据运维检查规则运行环境和快照。 `rejected` 进入质控异常核对，由业务责任人处理数据问题。 |

作业耗时从平台登记时点起算。正式告警阈值按院方确认的采集窗口和批次耗时调整。采集及对账操作沿用现有授权和状态迁移流程。[采集操作](modules/integration-collector.md) · [重跑对账](modules/integration-replay.md)

## 容量和权限回归

在隔离环境准备已索引档案、权限样本及测试账号。使用同一请求参数逐档增加并发，记录应用和依赖版本、机器配置、档案及正文分块数量。工具检查每次查询是否命中指定档案，并用独立账号验证同一查询无返回。工具输出 P50、P95、P99、吞吐和异常计数。验收时使用院方签认的查询组合和目标规模。

```bash
cd backend
.venv/bin/python -m app.plugin.module_hospital.operations.load \
  --base-url http://127.0.0.1:18001/ \
  --token-file /controlled/reader.token --denied-token-file /controlled/denied.token \
  --query 十月质量报告 --mode body --expected-version 42 \
  --requests 96 --concurrency 1 8 24 --p95-ms 3000
```

其中版本号、接口、账号和关键词采用现场样本。凭据文件按会话令牌要求保护。

### 2026 年 12 月 1 日本机基线

在 macOS 14.7 arm64 工作站，使用单进程 Uvicorn、ARQ、Docker PostgreSQL 16、Redis 7.4.10 和 SeaweedFS 3.99。样本含 1,000 条合成档案目录记录、10,000 个合成正文分块及一份经审核发布的测试报告。通过 PostgreSQL 正文索引查询同一关键词，每档发出 96 次请求，并用独立账号复查授权边界。

| 并发 | P50（毫秒） | P95（毫秒） | P99（毫秒） | 请求/秒 |
| --- | ---: | ---: | ---: | ---: |
| 1 | 448.48 | 492.42 | 621.56 | 2.19 |
| 8 | 572.94 | 783.91 | 790.48 | 16.68 |
| 24 | 504.42 | 947.34 | 996.33 | 39.79 |

表中为最近一次测量结果。首次测量的 P95 分别为 123.47、336.04 和 838.54 毫秒。每轮授权账号 288 次均命中预期版本，独立受限账号三次查询均为空。院方验收待用签认规模、查询组合、实际网络和部署拓扑复测，启用 Milvus 时同时验证向量投影。

## 升级、恢复和回退

1. 固定 API、Worker 和前端制品，记录数据库当前版本、目标 Alembic 版本、对象桶与索引配置。为经过授权的现有样本选定一条已发布档案、一轮已定稿评审和一次成功指标运行。先在副本完成升级和回归。
2. 到发布窗口后暂停新写入和后台任务，记录在途任务，取得 PostgreSQL、私有对象桶、用户文件和必要索引的同一恢复点。对象备份保留已引用的键及版本标识。确认签认的目标和回退时限后开始升级。
3. 按已批准的目标版本执行 Alembic。先检查就绪、监控和 Worker，再复核授权与撤权、带水印调阅、索引和已冻结报表。通过后逐步恢复写入。
4. 出现关键故障时暂停新写入和 Worker。应用版本兼容当前数据库时切回已保留制品。需要恢复数据时，将 PostgreSQL、对象和索引按同一恢复点恢复到隔离目标，核对完成后切换。记录恢复点之后的写入并按院方流程对账，重新建立会话。迁移中已有历史数据时保留台账，新表存在依赖或保留约束时通过恢复点演练，不直接删除历史。
5. 恢复验收保留源与恢复后报告，记录停写时刻、恢复点时间、全链路恢复可用时刻和数据缺口，分别核算实际 RTO 与 RPO。

恢复核对命令在源和恢复目标各执行一次。PostgreSQL 连接和私有 S3 配置分别指向对应环境。在清单中的选定档案上，核对对象 SHA-256、实际元数据、索引分块及两类账号权限，并对照数据库版本、业务表数量、评审定稿事件和指标快照。

```bash
.venv/bin/python -m app.plugin.module_hospital.operations.recovery snapshot \
  --tenant HOSPITAL --version-id 42 --reader-id 203 --denied-id 410 \
  --round-id 17 --run-id 27 > /controlled/source.json

.venv/bin/python -m app.plugin.module_hospital.operations.recovery compare \
  /controlled/source.json /controlled/restored.json
```

在仓库根执行 `bash backend/tests/hospital_ops_rehearsal.sh` 可复现本机隔离演练。脚本创建独立的 PostgreSQL、Redis 和 SeaweedFS，使用合成业务数据和已提供的评审标准样例。退出时移除本次容器、网络和数据卷。设置 `HOSPITAL_OPS_KEEP_VOLUMES=1` 可保留源和恢复的数据卷。备份、压测与核对报告保存在脚本开头显示的私有临时目录。

2026 年 12 月 1 日本机演练从 `20261201_hospital_identity` 升级至 `20261201_hospital_archive_import`。新增表写入业务数据前完成降级和再次升级，原租户记录保留。停止 SeaweedFS 和 ARQ 后，采集端报告私有存储不可用与六类 Worker 心跳失效，数据库、Redis 和采集端仍可用。Prometheus 3.5.0 的规则测试通过。

从已取得的 PostgreSQL 和 SeaweedFS 备份恢复到独立数据库与存储卷，最近一次至完成恢复清单核对用时 33.64 秒。数据库版本、14 张业务表行数、样本原件回读哈希及元数据、允许与拒绝两类账号权限、正文索引、评审定稿事件和指标快照核对一致。该计时从开始装载已有备份到清单核对完成，院方 RTO 按停写至全链路恢复可用核算，RPO 按恢复点与实际数据缺口核算。

### 第六阶段恢复核对

在现有 `recovery snapshot` 命令上加以下选项。源端和恢复目标使用同一组样本编号，再执行 `recovery compare`。

| 选项 | 核对内容 |
| --- | --- |
| `--submission-id`、`--integration-reader-id` | 已提交报送的原件和回执、办理事件、补报更正关联、冻结发布组合和执行绑定、标准行输出、采集批次和当前水位、原质控证据。账号须有报送复核权及样本版本查看权。 |
| `--match-id`、`--replay-id` | 指定报送批次下的核对与历史复现摘要。 |
| `--reconciliation-report-id` | 已发布的院省差异报告、档案原件及冻结来源快照。指定报送复核账号时由该账号核对报告，否则沿用基础恢复样本的档案读取账号。 |

数据库和对象存储核对完成后，在授权范围内验证暂存库及采集、质控运行环境。保留阶段 6 样本所需的暂存数据和固定连接配置，使用「历史复现」按原版本重算。按源端留存情况记录缺失的快照和省端核对覆盖范围。[历史复现操作](modules/integration-standard-history.md)

```bash
HOSPITAL_OPS_INCLUDE_INTEGRATION=1 bash backend/tests/hospital_ops_rehearsal.sh
```

该演练在隔离环境加入合成院省报送、核对、复现与报告样本，再执行 PostgreSQL 和私有对象存储恢复。测试环境使用 `HOSPITAL_TEST_QUALITY_PYTHON` 指定 Great Expectations 的 Python 路径时，样本目标质控使用该环境。

2026 年 12 月 10 日本机演练中，Prometheus 3.5.0 规则验证通过。停止 SeaweedFS 和 Worker 后，受控采集端检测到私有存储不可用和指标 Worker 心跳过期。从已有备份开始恢复，至报送、两级回执、历史复现及院省报告的证据和原件指纹核对一致，共用时 28.74 秒。正式恢复指标按目标环境和院方确认的数据规模另行验收。

## 第六阶段交付和接收

按实施计划记录机构、接口、授权编号、业务日期范围、部署版本和证据对应关系。使用现有「推广与移交」登记院方批准的现场凭据及指定的运维接收人。

| 核对项 | 交接材料和责任 |
| --- | --- |
| 源系统与采集 | 院方接口责任人确认只读授权、源端负载、全量增量、更新删除、结构变化、重跑对账和提交水位。数据运维接收固定连接器、驱动、部署配置和调度归属。 |
| 质控、口径与指标 | 数据归口部门确认规则和正式版本来源、生效区间、双版本试算及真实数据指标结果。平台运维接收执行环境、规则版本和错误排查方式。 |
| 院省核对及整改 | 报送责任人与复核员确认报送批次、实际回执、差异整改、补报复现和审核报告。省端材料缺失时记录院端已验范围及待联调范围。 |
| 监控与恢复 | 数据运维确认告警渠道和响应接手，信息部门留存源端与恢复后的指纹报告，按正式环境记录实际 RPO、RTO 与暂存快照覆盖情况。 |

[医院平台交付实施计划](../../../outputs/医院平台交付实施计划.md) · [推广与移交流程](modules/rollout.md)
