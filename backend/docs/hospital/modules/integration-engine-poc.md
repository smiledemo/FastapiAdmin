# 采集与质控引擎 PoC

## 引擎与运行环境

6A 使用 Apache SeaTunnel 2.3.12 的 Zeta 本地模式执行 PostgreSQL JDBC 批采集，使用 Great Expectations Core 1.9.3 执行 DataFrame 质控。选用 Zeta 可直接运行 JDBC 任务，选用 GX Core 可在独立 Python 环境中复用现有 Python 技术栈。已在 Apple Silicon、Java 8u421、Python 3.12.13、Docker Desktop 和 PostgreSQL 16.15 上执行。

| 依赖 | 版本与许可 | 发布依据 |
| --- | --- | --- |
| SeaTunnel Zeta 与 JDBC 连接器 | 2.3.12，Apache-2.0 | [Apache 发行归档](https://archive.apache.org/dist/seatunnel/2.3.12/) · [Maven Central 连接器](https://repo.maven.apache.org/maven2/org/apache/seatunnel/connector-jdbc/2.3.12/) |
| PostgreSQL JDBC 驱动 | 42.7.8，BSD-2-Clause | [Maven Central 驱动](https://repo.maven.apache.org/maven2/org/postgresql/postgresql/42.7.8/) · [驱动许可](https://github.com/pgjdbc/pgjdbc/blob/REL42.7.8/LICENSE) |
| Great Expectations Core | 1.9.3，Apache-2.0 | [PyPI 发行](https://pypi.org/project/great-expectations/1.9.3/) |

## 本地复现

从仓库根目录执行以下命令。需要 Python 3.12、Java、uv，以及 Docker 中已存在的 `postgres:16` 镜像。也可通过 `--postgres-image` 指定可用的本地 PostgreSQL 16 镜像。验证使用的本地镜像 ID 为 `sha256:a3b7f434b2dc57ce85a67e171163eb8ab1a1ebcb39d27484661f26b1dfbe30d6`。

```bash
set -e
poc_dir="$(mktemp -d)"
sea="https://archive.apache.org/dist/seatunnel/2.3.12"
maven="https://repo.maven.apache.org/maven2/org"
curl -fL "$sea/apache-seatunnel-2.3.12-bin.tar.gz" -o "$poc_dir/seatunnel.tgz"
curl -fL "$maven/apache/seatunnel/connector-jdbc/2.3.12/connector-jdbc-2.3.12.jar" \
  -o "$poc_dir/connector-jdbc-2.3.12.jar"
curl -fL "$maven/postgresql/postgresql/42.7.8/postgresql-42.7.8.jar" \
  -o "$poc_dir/postgresql-42.7.8.jar"
uv venv --python 3.12 "$poc_dir/quality-env"
uv pip install --python "$poc_dir/quality-env/bin/python" \
  -r backend/tests/hospital_engine_poc/requirements.txt
"$poc_dir/quality-env/bin/python" backend/tests/hospital_engine_poc/run.py \
  --archive "$poc_dir/seatunnel.tgz" --output "$poc_dir/result"
```

运行器会在解包前核对发行包的 Apache SHA-512 和两个 JAR 的固定 SHA-256。每次创建独立的源库与暂存库容器，使用回环地址及动态端口。源账号只获得夹具表的查询权限。脚本完成或抛错时移除本次容器及其卷，保留各次 SeaTunnel 任务日志。所有断言通过后才写出 `report.json`，其中包含源查询统计、批次与快照摘要、质控放行状态和异常明细。[PoC 运行器](../../../tests/hospital_engine_poc/run.py)

## 验收结果

| 场景 | 本地实测 |
| --- | --- |
| 全量采集 | 读出并核对 2 行，固定行顺序后生成快照 SHA-256 |
| 增量、更新与删除 | 水位使用变更时间与事件 ID 的组合。下界 `(00:00:00, 2)` 排除，上界 `(00:00:01, 5)` 包含。同批接收事件 3、4、5，分别更新 101、删除 102、插入 104。同时间戳且超出上界的事件 6 留待下一批 |
| 结构变更 | 变更表新增字段后，脚本对照源结构签名拦截采集。移除字段并再次核对后恢复 |
| 源库不可达与恢复 | 先用真实引擎落入一条部分数据，再停源库验证 JDBC 连接失败。失败时暂存记录、全量快照和批次登记保持原状。源库恢复后按原水位重跑，合并到 3 条唯一事件 |
| 对账与幂等 | 源端独立按固定上界重建预期快照。增量及同批重跑均得到 2 行、一条批次记录及相同内容哈希 |
| 质控与放行 | 用采集快照扩展正反例，验证 22 项规则，覆盖完整性、唯一性、格式、数值范围、代码集、跨表引用、日期先后和统计勾稽。正常样本可放行，异常样本被拦截，命中 21 条异常 |
| 异常定位与去重 | 每条异常以批次 ID、规则版本、规则 ID、原始记录 ID 标识。调整样本行顺序后重跑，去重后的异常数和异常标识一致 |

复现批次为 `synthetic-visits-560d093aa5e9e44d`，规则版本为 `synthetic-visits-v1`。全量快照 SHA-256 为 `cb49665c98201beb850b648b222138aa119843b6837c247358a1580db3e5072b`，增量和重跑快照均为 `4eb6e44391ffea36cc031ac91fc34f637d25d974275389e58673e0611d0c593d`。

源 SQL 使用单并行度和 10 秒会话语句超时。一次复跑的 `EXPLAIN ANALYZE` 返回 3 行，耗时约 0.1 毫秒，共命中 8 个共享缓冲块，物理读取为 0。单次 Zeta 成功任务约 5 秒，含 JVM 与本地引擎启动。上述数值仅用于复现小样本，院方负载能力仍须采样和压测。跨表规则把两张合成维表加载为参照集合，统计关系在内存中生成比较列，由 GX Core 计算失败明细。[质控规则样本](../../../tests/hospital_engine_poc/quality.py)

## 下一项

按开发顺序进入 6A「只读授权」。院方接口清单、正式省标和试点签认仍待提供。取得授权后，需在实际源版本上验证源端负载、真实水位和删除语义、全量切点与并发写入的一致性、运行途中断连后的恢复，以及驱动和引擎依赖的部署准入。当前 PoC 使用单写入者生成的不可变合成事件，断连发生在连接阶段，部分落地由单独的任务构造。实际源端读取和正式指标放行需进入后续工作包。[数据接入摸底](integration-inventory.md)
