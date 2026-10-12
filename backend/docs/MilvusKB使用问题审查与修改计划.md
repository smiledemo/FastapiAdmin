# MilvusKB 使用问题审查与修改计划

## 1. 审查结论

当前项目中的 `MilvusKB` **尚不能可靠完成文件解析、索引和检索闭环**。静态语法检查可以通过，但存在多处运行时阻断，其中最先发生的是无参实例化、实例方法被当作类方法调用，以及异步模型查询被同步调用。即使修复这些调用问题，Milvus 数据库别名、重建集合时直接删库、重建索引非原子、检索功能未实现等问题仍会影响数据正确性和可用性。

本结论基于以下代码的静态调用链审查：

- `app/plugin/module_knowledge/implementations/milvus.py`
- `app/plugin/module_knowledge/base.py`
- `app/plugin/module_knowledge/knowledge_base/service.py`
- `app/ai_services/knowledge_task_service.py`
- `app/plugin/module_knowledge/models/embed.py`
- `app/plugin/module_model_provider/model_provider/crud.py`
- `app/plugin/module_knowledge/graphs/milvus_graph_vector_store.py`

说明：本次未连接真实 Milvus、PostgreSQL、MinIO 和 embedding 服务执行集成测试，因此兼容性类问题仍需按本文测试计划验证。

### 实施状态（2026-10-12）

已完成解析/索引主链路的代码修复，包括统一实例构造与服务入口、异步模型解析、后台任务必填配置、统计刷新签名、ORM 模型查询、Milvus database alias、连接懒加载、并发建集合保护、schema 不兼容时禁止自动删 collection、load 异常传播、删除表达式转义，以及在删除旧索引前先完成新内容的分块与 embedding。

按当前要求，真实向量、BM25、混合、重排及图检索查询能力暂未补齐。跨 PostgreSQL/Milvus 的完全原子版本切换仍需要后续 schema 与迁移设计，当前实现只降低了 embedding 阶段失败导致旧索引丢失的风险。

## 2. 已确认问题

### P0-1：多处无参实例化 `MilvusKB`，运行时立即失败

`MilvusKB.__init__` 要求必填参数 `work_dir`（`milvus.py:285`），但以下路径调用了 `MilvusKB()`：

- `knowledge_base/service.py:54`：解析文件。
- `knowledge_base/service.py:91`：索引文件。
- `knowledge_task_service.py:218、220、227、299`：单文件和待处理批次任务。

实际结果是抛出 `TypeError: MilvusKB.__init__() missing 1 required positional argument: 'work_dir'`，业务尚未进入 Milvus 连接或文件处理逻辑。

### P0-2：实例方法 `update_file_params` 被当作类方法调用

`KnowledgeBase.update_file_params` 是实例方法（`base.py:409`），但 `knowledge_base/service.py:68` 使用 `MilvusKB.update_file_params(...)` 调用。此时第一个位置参数 `kb_id` 会被绑定到 `self`，其余参数整体错位，最终会出现缺参或参数绑定错误。

### P0-3：异步模型查询被同步调用，首次索引必然失败

`ModelProviderMapper.get_model_info` 是 `async def`（`model_provider/crud.py:169`），但存在两条同步调用：

- `milvus.py:347` 的 `_create_kb_instance_sync`；
- `models/embed.py:412` 的 `select_embedding_model`。

两处拿到的都是 coroutine，而不是 `ModelInfo`。例如 `milvus.py:348` 随即访问 `embedding_info.model_type`，会触发 `AttributeError`，并伴随 coroutine 未 await 警告。

此外，`_create_kb_instance_sync` 被放入 `asyncio.to_thread`，不能简单地在其中补一个 `await`；需要重新划分异步查询和同步 Milvus I/O 的边界。

### P0-4：服务层统计刷新方法的签名与调用不一致

`KnowledgeBasesService._run_with_stats_refresh` 调用 `_refresh_database_stats(kb_id)`（`knowledge_base/service.py:153、158`），但后者签名为 `(self, auth, redis, kb_id, stats=None)`（同文件 `161-167`）。成功或失败后的统计刷新都会抛 `TypeError`。

这意味着即便底层解析/索引成功，服务接口仍可能最终向上报告失败；若底层操作本身失败，统计刷新异常虽然被捕获，但会制造额外噪声。

### P0-5：后台任务绕过统一服务，且遗漏必填业务配置

`knowledge_task_service.py:220-233、299-305` 直接调用 `MilvusKB.parse_file/index_file`。除了无参构造问题外：

- `parse_file` 必须传入 `additional_params`；
- `index_file` 必须传入 `embedding_model_spec` 和 `additional_params`。

这些调用均未提供必填关键字参数。相同文件的其他分支又通过 `KnowledgeBasesService` 调用，形成两套行为不一致的入口。

### P0-6：项目只声明了检索配置，实际没有 Milvus 检索实现

`MilvusRetrievalConfig` 暴露了向量、BM25、混合权重、重排和图检索参数，并导入了 `AnnSearchRequest`、`WeightedRanker`，但 `milvus.py` 中没有 `search`、`hybrid_search` 或等价查询方法；全项目对 Milvus collection 的直接读取仅用于删除前的存在性检查。

因此当前实现最多是“写入/删除适配器”，不是描述中所称的完整“生产级向量知识库”。配置项 `search_mode` 也只提供 `vector` 选项，BM25 与混合检索配置实际上不可达。

### P1-1：Milvus 数据库操作没有绑定自定义 connection alias

连接使用了自定义 alias（`milvus.py:320`），但 `db.list_database/create_database/using_database`（`324-326`）没有传 `using=self.connection_alias`。PyMilvus ORM 数据库 API 默认针对 `default` alias；项目只建立自定义 alias 时，数据库操作可能失败并被捕获，然后 collection 实际落入默认数据库，而不是配置的 `yuxi`。

图向量存储 `milvus_graph_vector_store.py` 存在相同问题。与此同时，`MilvusKB` 的 `milvus_db` 没有读取 `MILVUS_DB` 环境变量，而图存储会读取，进一步增加两个存储落在不同数据库的风险。

### P1-2：模型/schema 不匹配时直接删除整个 collection，存在不可恢复的数据丢失

`milvus.py:362-373` 只要模型描述不匹配或缺少 BM25 schema，就立即 `drop_collection` 并新建集合：

- 没有备份、迁移或二次确认；
- 新集合创建失败时旧数据已经删除；
- PostgreSQL 中的 chunk 事实和文件 `INDEXED` 状态不会同步重置；
- 仅以 `model_id in description` 判断模型是否相同，未校验 provider、向量维度和 schema 版本，既可能误判相同，也可能误删。

自动升级 schema 不应以在线请求中直接 drop collection 的方式实现。

### P1-3：重新索引先删除旧数据，再生成并写入新数据，失败后文件不可用

`index_file` 在 `milvus.py:785` 先调用 `delete_file_chunks_only`，随后才执行 embedding 和分批写入。embedding 服务异常、进程退出或任一批写入失败时，旧索引和 PostgreSQL chunk 已被删除，文件状态变成 `ERROR_INDEXING`，无法继续使用旧版本。

应改为版本化/影子写入：新版本全部写入并校验成功后，再切换可见版本并清理旧版本。

### P1-4：Milvus 与 PostgreSQL 的“双写回滚”不能保证一致性

每批数据通过 `asyncio.gather` 并行写入两个存储（`milvus.py:595-611`），失败后以 `file_id` 尝试删除双方数据。风险包括：

- 进程在成功写一侧、执行补偿前崩溃；
- 补偿删除本身失败；
- 多批写入时，一批失败会删除此前已成功的全部批次；
- 没有持久化写入版本或 outbox，无法可靠识别、修复孤儿数据。

至少需要幂等写入 ID、索引版本、可重试补偿任务及一致性巡检。

### P1-5：collection 加载失败被吞掉，错误延迟到后续写入

`_initialize_kb_instance` 捕获所有异常只记录 warning（`milvus.py:507-513`），随后仍缓存并返回 collection。这样会把明确的 load/index 问题变成稍后发生、上下文更差的 insert/search 异常。初始化失败应直接终止当前操作，且不能缓存失败对象。

### P1-6：连接 alias 只取决于 `work_dir`，可能复用错误连接

alias 为 `milvus_{hash(work_dir)}`（`milvus.py:306`），不包含 URI、数据库或 token。相同工作目录下若配置发生变化，PyMilvus 可能复用同名旧连接；多个配置不同的实例也会冲突。alias 应至少包含规范化后的 URI 和数据库，连接前还应验证现有连接配置或显式断开重连。

### P2-1：删除表达式由字符串直接拼接

`milvus.py:654` 将 `file_id` 拼入 Milvus 表达式。当前系统生成的 ID 可能是安全字符，但该方法没有在边界处保证这一点；包含引号或表达式字符的 ID 会导致语法错误，甚至改变过滤条件。应集中实现 Milvus 字符串字面量转义，或对业务 ID 做严格格式校验。

### P2-2：配置与实现存在漂移和无效代码

- `MILVUS_QUERY_OFFLOAD_LIMIT`、`_milvus_query_offload_semaphore_refs` 未使用；
- `AnnSearchRequest`、`WeightedRanker`、`CustomException` 未使用；
- `MILVUS_AVAILABLE` 被固定为 `True`，不能反映导入是否成功；
- `BaseEmbeddingModel` 保存的是拼写错误的 `bacth_size`，而 `MilvusKB` 读取 `batch_size`，目前总是回退为 40；
- `_get_or_create_milvus_collection` 将根因吞掉并返回 `None`，上层只得到笼统的 “Failed to get Milvus collection”。

这些迹象表明混合检索/并发控制实现尚未完成，建议在补齐实现前不要向前端暴露对应能力。

## 3. 修改计划

### 阶段一：修通唯一调用链（P0）

1. 提供统一的 `MilvusKB` 工厂或依赖：集中生成 `work_dir`，读取 URI/token/database，并管理实例生命周期；禁止业务代码直接 `MilvusKB()`。
2. 所有解析、参数更新、索引任务统一调用 `KnowledgeBasesService`；服务先读取 `KnowledgeBaseConfig`，再将 `embedding_model_spec`、`additional_params` 完整传入底层。
3. 将 `get_kb_config`、`_run_with_stats_refresh`、`_refresh_database_stats` 的 classmethod/实例方法风格和签名统一，移除已经不需要的 `auth/redis/stats` 参数或在调用方正确提供。
4. 将模型信息查询保留在异步层：先 `await ModelProviderMapper.get_model_info(spec)` 得到不可变的 `ModelInfo`，再把纯 Milvus 同步 I/O 和该对象一起交给 `to_thread`。同步的 `select_embedding_model` 改为接收已解析的 `ModelInfo`，或整体改为异步工厂。
5. 为解析、更新参数、首次索引、重复索引和批量任务各补一条调用契约测试，确保没有缺参和 coroutine 误用。

### 阶段二：修复连接与 schema 生命周期（P1）

1. 所有 `db.*` 调用显式传相同的 `using` alias；`MilvusKB` 与图存储统一读取 `MILVUS_DB`，并在连接后验证当前数据库。
2. alias 由 `uri + database + work_dir` 生成；处理同 alias 已连接但配置不同的情况。
3. collection description 改为机器可解析的版本元数据，至少记录 provider、model_id、dimension、schema_version、metric。
4. 禁止请求路径自动 drop collection。模型或 schema 不兼容时返回明确的“需要迁移”错误，由独立迁移任务创建新 collection、回填、校验、原子切换，最后延迟清理旧 collection。
5. collection 创建增加并发保护和“已存在”重试，以应对多个 worker 同时首次索引。

### 阶段三：保证重建索引与双写一致性（P1）

1. 为 chunk 增加 `index_version`/`generation_id`；新版本写入时不删除当前可见版本。
2. 所有 embedding 完成后再分批写入；写完校验数量、向量维度和主键唯一性，然后在 PostgreSQL 事务中切换可见版本。
3. 将 Milvus 清理记录写入 outbox/补偿任务；失败可重试，定期巡检 PostgreSQL 与 Milvus 的数量及孤儿记录。
4. 初始化、load、index 创建失败直接抛出保留根因的异常，不缓存不可用 collection。

### 阶段四：补齐真实检索能力（P0/P2）

1. 先实现并测试向量检索：查询向量生成、COSINE 搜索参数、阈值、top-k、字段映射和分数语义。
2. 再实现 BM25 与 hybrid search，使用 `AnnSearchRequest` 和 ranker；明确 `WeightedRanker` 分数是否能直接应用统一的 `similarity_threshold`。
3. 接入 reranker 和图检索前，先定义候选集大小、超时、降级策略和最终分数来源。
4. 前端配置只展示已实现的模式；未实现前移除 BM25/图/重排等无效参数和未使用代码。

### 阶段五：测试与上线验收

1. 单元测试：调用签名、模型工厂 await、配置合并、表达式转义、schema 兼容判断。
2. Milvus 集成测试：非 default database、首次并发建集合、插入/删除、进程重启后复用、错误维度、load 失败。
3. 故障注入：embedding 第 N 批失败、Milvus 写成功但 PostgreSQL 失败、补偿删除失败、worker 在双写中退出。
4. 端到端测试：上传 → 解析 → 索引 → 向量/BM25/混合检索 → 重建索引 → 删除，核对文件状态、chunk 数、token 数及两个存储的数据一致性。
5. 上线前准备迁移/回滚方案，禁止新版本启动时自动删除旧 collection。

## 4. 建议的实施顺序与验收门槛

| 优先级 | 内容 | 验收门槛 |
|---|---|---|
| P0 | 统一构造与服务调用、修复异步模型查询、修复统计签名 | 单文件和批量解析/索引无 `TypeError`、无 coroutine 警告 |
| P0 | 实现基础向量检索 | 已索引文档能稳定返回正确 chunk，top-k/阈值生效 |
| P1 | alias/database/schema 生命周期 | 数据确定写入目标 database，模型变化不会自动丢数据 |
| P1 | 版本化重建与双写补偿 | 任意单点失败仍保留旧可用索引，并可自动恢复一致性 |
| P2 | BM25、混合、重排、图检索与清理 | 每个对外配置均有实现、集成测试和明确降级行为 |

## 5. 本次检查方式

- 使用全项目文本检索核对 `MilvusKB`、Milvus API 和各业务入口。
- 使用 `python3 -m py_compile` 检查 `milvus.py`、知识库 service 和任务 service，三者语法检查通过。
- `uv run` 在当前受限环境中因用户目录缓存不可访问而未执行；这不影响上述由函数签名和异步类型直接确认的运行时问题。
- 后续已按“暂不补齐真实检索能力”的范围完成主链路修复，实施状态见本文开头。
