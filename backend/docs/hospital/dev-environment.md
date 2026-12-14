# 医院平台开发联调环境

本环境用于准备期 0.2 和后续医院模块联调。Docker Compose 启动 PostgreSQL、Redis、SeaweedFS 和 Milvus。API 与 ARQ Worker 由同一工作区的 Python 环境启动，共用数据库、Redis、存储、检索配置和用户工作目录。所有开发端口绑定到本机回环地址。

## 配置和启动

1. 在仓库根目录复制[配置模板](../../../docker/hospital-dev.env.example)。

   ```bash
   umask 077
   cp docker/hospital-dev.env.example docker/hospital-dev.env.local
   ```

   将 `SECRET_KEY`、`DATABASE_PASSWORD`、`REDIS_PASSWORD`、`MINIO_SECRET_KEY` 和 `HOSPITAL_ARCHIVE_S3_SECRET_KEY` 分别填入随机值，可用 `openssl rand -hex 24` 生成。既有联调文件补齐模板中的 `HOSPITAL_ARCHIVE_S3_*`。调整端口时同步更新应用地址与对应的 Compose 端口。将需要长期保留的 `YUXI_USER_DATA_DIR` 改为本机持久路径。保存配置后启动依赖服务。

   ```bash
   docker compose --env-file docker/hospital-dev.env.local \
     -f docker/docker-compose-hospital-dev.yaml up -d --wait
   ```

2. 在 `backend/` 安装锁定依赖。每个应用终端均加载同一环境文件。`ENVIRONMENT=prod` 在这里用于关闭热重载，服务目标由模板里的开发端口和账号决定。模板统一使用 `REDIS_*` 分项配置，使 API、调度器和 ARQ 指向同一 Redis 库。

   ```bash
   cd backend
   uv sync --locked
   set -a
   source ../docker/hospital-dev.env.local
   set +a
   ```

3. 仅首次使用空的本地开发库时运行下面的初始化。脚本创建医院迁移所引用的平台基础表，随后 Alembic 按序创建智能体、定时任务和医院模块表。已有开发库先查 `alembic current` 并备份，再根据[发布基线](release-baseline.md)指定需应用的目标版本。

   ```bash
   .venv/bin/python -m app.scripts.bootstrap_hospital_dev
   .venv/bin/alembic upgrade 20261201_hospital_archive_import
   .venv/bin/alembic current
   ```

4. 在两个已加载同一配置的终端分别启动 API 与 Worker。API 首次启动会补齐其他 ORM 表和种子数据，包括对话工作台的 `agent_project_details`。需要演示医院权限时，在 API 初始化后按[模块说明](modules/foundation.md)执行演示租户初始化。

   ```bash
   # API 终端
   .venv/bin/python main.py run --env=prod

   # Worker 终端
   .venv/bin/python main.py worker --env=prod

   # 第三个终端，按第 2 步加载配置后检查
   curl -fsS "http://127.0.0.1:$SERVER_PORT/common/health/ready"
   .venv/bin/arq --check app.ai_services.worker.WorkerSettings
   ```

本机使用 SeaweedFS 的 S3 接口与 MinIO SDK。医院联调或试点可将 `MINIO_ENDPOINT`、证书、访问密钥、桶和对象前缀填为院内 S3 配置，预建桶时设置 `MINIO_AUTO_CREATE_BUCKET=false`。Milvus 使用 `MILVUS_URI`、`MILVUS_DB` 和 `MILVUS_TOKEN`，API、Worker 和实际知识库配置应采用同一服务。Compose 的单机本地存储配置面向开发环境。正式联调按院内要求配置认证、TLS、持久卷和模型供应商。真实模型及检索效果使用经确认的样本验证。

## 备份与恢复

医院档案使用 `HOSPITAL_ARCHIVE_S3_BUCKET`、`HOSPITAL_ARCHIVE_S3_ACCESS_KEY` 和 `HOSPITAL_ARCHIVE_S3_SECRET_KEY`。医院账号只访问专用私有桶，通用文件和知识库账号不具备该桶权限。院内联调用独立身份预建桶，设置 `HOSPITAL_ARCHIVE_S3_AUTO_CREATE_BUCKET=false`，并限制匿名和公开访问。备份覆盖该专用桶，不单独将数据库回退作为文件恢复手段。

完整恢复点由同一时点的 PostgreSQL、S3 对象、用户文件及需要保留的索引组成。需要跨服务一致性时，先暂停写入和 Worker，等运行任务结束或记录其状态，再备份。恢复先写入隔离目标并校验，由运维确认后切换连接。

- **PostgreSQL** 使用 `pg_dump -Fc` 生成备份，以 `pg_restore --exit-on-error --no-owner` 恢复到新库。复核 Alembic 版本、业务表行数、对象引用、约束和抽样业务记录。
- **S3 和用户文件** 保存桶、键、版本、元数据及校验值。院内 S3 使用已验证的版本保留、复制或备份机制。恢复到隔离桶后按清单核对对象数量与 SHA-256，同时恢复 `YUXI_USER_DATA_DIR` 和独立持久化的技能源目录。
- **Redis** 开发 Compose 持久化 AOF。恢复后通过 PostgreSQL 中的持久任务和定时运行执行 Worker 对账，并核对滞留任务及重复投递。需保留的 Redis 业务数据通过独立实例备份和恢复，缓存和会话按恢复环境策略重建。
- **Milvus** 开发环境停机后可同时快照 `milvus_data` 卷内的本地索引和嵌入式 etcd。试点使用部署版本支持的备份方式，或从固定版本原件和分块记录重建索引。恢复后检查集合、记录数和代表性检索结果。

在仓库根目录执行以下开发库备份示例。恢复目标是同实例里的独立新库。

```bash
hospital_compose() {
  docker compose --env-file docker/hospital-dev.env.local \
    -f docker/docker-compose-hospital-dev.yaml "$@"
}
umask 077
backup_dir=$(mktemp -d)
restore_db="hospital_dev_restore_$(date +%Y%m%d%H%M%S)"
hospital_compose exec -T postgres sh -ec \
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$backup_dir/hospital.dump" &&
hospital_compose exec -T postgres sh -ec \
  'createdb -U "$POSTGRES_USER" "$1"' sh "$restore_db" &&
hospital_compose exec -T postgres sh -ec \
  'pg_restore -U "$POSTGRES_USER" -d "$1" --exit-on-error --no-owner' sh "$restore_db" < "$backup_dir/hospital.dump"
```

容量复测、依赖告警及发布回退见[医院运维演练说明](operations.md)。

## 实测记录

2026 年 11 月 25 日在本机独立 Compose 项目中，仅用生成的开发数据完成以下验证。

| 项目 | 结果 |
| --- | --- |
| PostgreSQL 16.15 | 空库在线升级至 `20261123_hospital_foundation`。从 `20261118_scheduled_agents` 升级保留了已有的样例项目，重复升级成功。API 补齐剩余表，医院演示租户初始化成功。 |
| API 与 Redis 7.4.10 | `/common/health/ready` 返回 HTTP 200，数据库和 Redis 状态均为 1。修正了 0.1 记录的整数状态比较。 |
| Worker | ARQ 启动成功，健康心跳检查通过。 |
| SeaweedFS 3.99 | 通过项目 S3 客户端上传、签名读取、拒绝匿名读取及删除。将样例恢复为独立对象后 SHA-256 一致。 |
| Milvus 2.6.24 | 写入合成向量，验证最近邻结果符合预期。 |
| PostgreSQL 恢复 | 备份恢复至独立库，Alembic 版本、任职 2 条、授权 3 条、资源 3 条及 `agent_project_details` 表与源库一致。 |
| 后端回归 | 334 项通过，另有 4 个子测试通过。 |

复现 SQLite 回归时从 `backend/` 运行 `.venv/bin/python -m pytest -q`。单独选取健康检查测试会遇到既有的 SQLite `JSONB` 编译问题，全量套件会加载定时任务测试里的转换器。

本次完成的是本机联调和样例恢复。医院目标环境的备份窗口、RPO/RTO、真实样本和系统恢复演练由对应交付阶段验收。
