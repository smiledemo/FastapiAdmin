# 医院模块文档

| 模块 | 文档 | 适用代码 | 维护职责 |
| --- | --- | --- | --- |
| 组织与权限 | [组织与权限使用及实现](foundation.md) | Alembic 版本 `20261125_hospital_grant_req`，依赖 `20261123_hospital_foundation` | 医院信息部门管理身份和初始化，权限管理员日常维护，安全审计员复核 |
| 档案目录、版本与文件 | [档案采集、审批、检索和受控利用](archive.md) | Alembic 版本 `20261127_hospital_work`，依赖 `20261127_hospital_scan_resume` | 档案管理人员维护分类及业务授权，平台团队维护采集、识别、存储和索引 |
| 巡查与等级评审 | [项目筹备、自评整改、多轮比较与应评](assessment.md) | Alembic 版本 `20261128_hospital_assess_rounds`，依赖 `20261128_hospital_assess_flow` | 院方标准管理员维护标准版本，项目统筹与协作科室维护分工和材料 |
| 会议与现场记录 | [会议、现场协同与离线材料](meeting.md) | Alembic 版本 `20261129_hospital_field`，依赖 `20261129_hospital_schedule` | 统筹员维护排程和签发材料，参会人办理待办、确认到场、回执并领取材料 |
| 指标中心 | [指标口径、快照运行与批次封账](metrics.md) | Alembic 版本 `20261201_hospital_metric_close`，依赖 `20261130_hospital_metric_access` | 归口人员维护口径和封账，计算员运行、复算并对照结果 |
| 统计报告 | [报告生成、审核与发布](reports.md) | Alembic 版本 `20261201_hospital_report`，依赖 `20261201_hospital_metric_close` | 科室制表人生成报告，档案审核员核对，发布归档员发布 |
| 医院统一身份 | [OIDC 接入与专家回收](identity.md) | Alembic 版本 `20261201_hospital_identity`，依赖 `20261201_hospital_report` | 信息部门配置提供方，权限管理员核对绑定和回收 |
| 历史档案迁移 | [抽样、分批登记与核对](archive-migration.md) | Alembic 版本 `20261201_hospital_archive_import`，依赖 `20261201_hospital_identity` | 档案部门确认清册和样本，执行人分批登记，审核人核对发布 |
| 推广与运维移交 | [院区推广、培训与运维移交](rollout.md) | Alembic 版本 `20261201_hospital_rollout`，依赖 `20261201_hospital_archive_import` | 权限管理员登记批次，安全审计员查阅，指定运维人员接收 |
| 档案处置 | [到期处置、暂停及正式移交](archive-disposition.md) | Alembic 版本 `20261201_hospital_disposal`，依赖 `20261201_hospital_rollout` | 档案经办、独立审核和指定接收人员按院方制度办理 |
| 数据治理工作台 | [采集、质控和省标版本操作](integration-workspaces.md) | 复用采集、质控和省标版本迁移 | 数据采集、质控及标准登记复核人员按各自权限操作 |
| 数据接入摸底 | [源系统接口与省标资料登记](integration-inventory.md) | Alembic 版本 `20261201_hospital_inventory`，依赖 `20261201_hospital_knowledge_home` | 数据接入登记员补齐台账，复核员核对接口及标准依据 |
| 采集与质控引擎 PoC | [运行方法及本地验收](integration-engine-poc.md) | `backend/tests/hospital_engine_poc/` | 平台团队复跑采集、重跑对账和质控，信息部门确认正式接入范围 |
| 数据采集只读授权 | [申请、审批、撤销和采集校验](integration-read-authorization.md) | Alembic 版本 `20261202_hospital_read_auth`，依赖 `20261201_hospital_inventory` | 接口归口人员提交申请，审批人核对源权限及凭据，院方信息部门配置账号与网络 |
| CollectorAdapter | [部署、采集接口和验收](integration-collector.md) | Alembic 版本 `20261202_hospital_collector`，依赖 `20261202_hospital_read_auth` | 数据采集操作员提交和查询，数据运维人员管理引擎、白名单模板和暂存库 |
| 采集批次与水位 | [批次提交、推进条件和验收](integration-watermark.md) | Alembic 版本 `20261202_hospital_watermark`，依赖 `20261202_hospital_collector` | 接口归口部门核对源端封闭边界，数据采集操作员登记和同步批次 |
| 采集重跑与对账 | [重跑、对账和失败区间恢复](integration-replay.md) | Alembic 版本 `20261203_hospital_replay`，依赖 `20261202_hospital_watermark` | 数据采集操作员发起重跑与对账，暂存库运维保留原始快照 |
| QualityAdapter 批次质控 | [规则映射、质控执行和放行](integration-quality.md) | Alembic 版本 `20261205_hospital_quality`，依赖 `20261203_hospital_replay` | 数据质控操作员执行检查，数据治理人员维护规则配置 |
| 质控规则和异常明细 | [发布规则及查询异常](integration-quality-rules.md) | Alembic 版本 `20261205_hospital_quality_rules`，依赖 `20261205_hospital_quality` | 规则管理员发布，异常复核人按已授权批次定位异常 |
| 省标数据集及字段 | [数据集登记、字段快照和历史版本](integration-standard-datasets.md) | Alembic 版本 `20261208_hospital_std_dataset`，依赖 `20261205_hospital_quality_rules` | 数据治理登记员核对来源和字段，复核员查询版本 |
| 省标代码集 | [代码集版本、值域查询和字段引用](integration-standard-codesets.md) | Alembic 版本 `20261208_hospital_std_codeset`，依赖 `20261208_hospital_std_dataset` | 数据治理登记员核对编码及来源，复核员查询历史版本 |
| 省标映射转换 | [映射版本、转换规则与样本试转](integration-standard-mapping.md) | Alembic 版本 `20261208_hospital_std_mapping`，依赖 `20261208_hospital_std_codeset` | 数据接入登记员登记并试转，复核员查询冻结版本 |
| 省标质控及口径版本 | [质控规则、指标版本与字段绑定](integration-standard-governance.md) | Alembic 版本 `20261208_hospital_std_govern`，依赖 `20261208_hospital_std_mapping` | 登记员冻结质控规则与口径，复核员按权限查询 |
| 省标发布组合 | [组合草稿、固定引用和一致性校验](integration-standard-release.md) | Alembic 版本 `20261208_hospital_std_bundle`，依赖 `20261208_hospital_std_govern` | 登记员组合固定版本，复核员按指标权限查阅 |
| 省标变更审批 | [提交、退回、撤回、批准及审批历史](integration-standard-review.md) | Alembic 版本 `20261208_hospital_std_review`，依赖 `20261208_hospital_std_bundle` | 登记员提交，独立复核员决定 |
| 省标影响分析 | [冻结版本比较、时间线和血缘](integration-standard-impact.md) | Alembic 版本 `20261208_hospital_std_impact`，依赖 `20261208_hospital_std_review` | 治理人员核对变更，数据和业务归口人员确认受影响范围 |
| 省标双版本试算 | [固定规则、固定快照及复现校验](integration-standard-trial.md) | Alembic 版本 `20261208_hospital_std_trial`，依赖 `20261208_hospital_std_impact` | 采集质控和指标运行人员核对差异并保留试算证据 |
| 省标生效选择 | [发布、定时生效、回退与执行绑定](integration-standard-effective.md) | Alembic 版本 `20261209_hospital_std_effect`，依赖 `20261208_hospital_std_trial` | 发布复核员登记生效决策，登记员按业务日期绑定执行版本 |
| 省标中间库 | [固定版本入库、目标质控和受控批次查询](integration-standard-warehouse.md) | Alembic 版本 `20261210_hospital_warehouse`，依赖 `20261209_hospital_std_effect` | 采集与质控操作员核验源快照，归口人员办理中间库批次 |
| 省标报送批次与反馈 | [原件冻结、提交登记和两阶段回执](integration-standard-submission.md) | Alembic 版本 `20261210_hospital_submission`，依赖 `20261210_hospital_warehouse` | 报送经办员保存原文件及提交记录，独立复核员核对材料并登记回执 |
| 院省明细匹配 | [固定范围、明细匹配及异常定位](integration-standard-matching.md) | Alembic 版本 `20261210_hospital_detail_match`，依赖 `20261210_hospital_submission` | 报送复核员核验来源、匹配明细并核对疑似拆并 |
| 院省差异归因 | [规则提示、独立审核及合理口径说明](integration-standard-attribution.md) | Alembic 版本 `20261210_hospital_attribution`，依赖 `20261210_hospital_detail_match` | 报送复核员核对归因和凭据，另一名复核员确认或退回 |
| 院省整改复核 | [派发、重复关联、逾期升级及复核](integration-standard-remediation.md) | Alembic 版本 `20261210_hospital_remediation`，依赖 `20261210_hospital_attribution` | 报送复核员派发，责任人举证，独立复核人决定关闭或退回 |
| 省标补报更正 | [补报、更正及批次关系](integration-standard-amendment.md) | Alembic 版本 `20261210_hospital_amendment`，依赖 `20261210_hospital_remediation` | 报送经办人登记新原件，独立复核后登记提交 |
| 省标历史复现与院省报告 | [按原版本重算、明细复现及周期报告](integration-standard-history.md) | Alembic 版本 `20261210_hospital_history`，依赖 `20261210_hospital_amendment` | 报送复核员查阅，兼具质控权限可重算，复用档案制表与审核发布 |
