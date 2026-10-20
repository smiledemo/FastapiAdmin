from __future__ import annotations

import asyncio
import json
import time
import weakref
from typing import Any

from app.plugin.module_knowledge.graphs.extractors import GraphExtractor, GraphExtractorFactory, normalize_extraction_result
from app.plugin.module_knowledge.graphs.graph_utils import (
    build_graph_payload,
    compute_entity_id,
    compute_triple_id,
    cypher_merge_chunk,
    cypher_merge_entity_mention,
    cypher_merge_relation,
    normalize_entity_name,
)
from app.plugin.module_knowledge.graphs.milvus_graph_vector_store import MilvusGraphVectorStore
from app.plugin.module_knowledge.knowledge_base.crud import KnowledgeBasesMapper
from app.plugin.module_knowledge.knowledge_chunk.crud import KnowledgeChunkMapper
from app.plugin.module_knowledge.knowledge_graph.crud import KnowledgeGraphMapper
from app.utils.datetime_utils import utc_isoformat
from app.core.neo4j_manager import (
    Neo4jConnectionManager,
    get_shared_neo4j_connection,
    neo4j_read,
    neo4j_write,
    safe_neo4j_label,
)
from app.core.logger import logger

GRAPH_CONFIG_KEY = "graph_build_config"
GRAPH_TASK_TYPE = "knowledge_graph_index"
NEO4J_QUERY_OFFLOAD_LIMIT = 8
# 数据库游标每次预取的 chunk 数量边界，只控制查询频率和单页内存，不限制 LLM 并发。
# 实际 LLM 并发只由 extractor_options.concurrency_count 决定；预取量会按其两倍动态计算后落在此范围内。
GRAPH_BUILD_FETCH_MIN_SIZE = 100
GRAPH_BUILD_FETCH_MAX_SIZE = 1000
# 构建任务 INFO 汇总日志与前端进度更新间隔；单个 chunk 的耗时明细使用 DEBUG 日志。
GRAPH_BUILD_LOG_INTERVAL_SECONDS = 5.0
GRAPH_VECTOR_BATCH_SIZE = 100
GRAPH_VECTOR_LEASE_SECONDS = 300
GRAPH_VECTOR_FLUSH_INTERVAL_SECONDS = 0.2
GRAPH_EXTRACTION_MAX_ATTEMPTS = 3
GRAPH_EXTRACTION_RETRY_DELAYS_SECONDS = (2.0, 10.0)
_neo4j_query_offload_semaphore_refs: dict[
    int,
    tuple[weakref.ReferenceType[asyncio.AbstractEventLoop], weakref.ReferenceType[asyncio.Semaphore]],
] = {}


def _get_neo4j_query_offload_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    loop_id = id(loop)
    entry = _neo4j_query_offload_semaphore_refs.get(loop_id)
    if entry is not None:
        loop_ref, semaphore_ref = entry
        semaphore = semaphore_ref()
        if loop_ref() is loop and semaphore is not None:
            return semaphore

    semaphore = asyncio.Semaphore(NEO4J_QUERY_OFFLOAD_LIMIT)

    def cleanup(ref, stale_loop_id=loop_id):
        current_entry = _neo4j_query_offload_semaphore_refs.get(stale_loop_id)
        if current_entry is not None and current_entry[1] is ref:
            _neo4j_query_offload_semaphore_refs.pop(stale_loop_id, None)

    _neo4j_query_offload_semaphore_refs[loop_id] = (weakref.ref(loop), weakref.ref(semaphore, cleanup))
    return semaphore


async def _run_neo4j_query_io(func, /, *args, **kwargs):
    semaphore = _get_neo4j_query_offload_semaphore()
    await semaphore.acquire()
    task = asyncio.create_task(asyncio.to_thread(func, *args, **kwargs))

    def release_capacity(completed_task: asyncio.Task):
        semaphore.release()
        if completed_task.cancelled():
            return
        completed_task.exception()

    task.add_done_callback(release_capacity)
    return await asyncio.shield(task)


class MilvusGraphService:
    def __init__(
        self,
        *,
        kb_id: str | None = None,
        kb_repo: KnowledgeBasesMapper | None = None,
        chunk_repo: KnowledgeChunkMapper | None = None,
        graph_repo: KnowledgeGraphMapper | None = None,
        graph_vector_store: MilvusGraphVectorStore | None = None,
        neo4j_connection: Neo4jConnectionManager | None = None,
    ):
        self.kb_id = kb_id
        self.kb_repo = kb_repo or KnowledgeBasesMapper()
        self.chunk_repo = chunk_repo or KnowledgeChunkMapper()
        self.graph_repo = graph_repo or KnowledgeGraphMapper()
        self._graph_vector_store = graph_vector_store
        self._graph_vector_store_lock = asyncio.Lock()
        self._connection = neo4j_connection

    @property
    def connection(self) -> Neo4jConnectionManager:
        if self._connection is None:
            self._connection = get_shared_neo4j_connection()
        return self._connection

    @property
    def graph_vector_store(self) -> MilvusGraphVectorStore:
        if self._graph_vector_store is None:
            self._graph_vector_store = MilvusGraphVectorStore()
        return self._graph_vector_store

    async def get_graph_vector_store(self) -> MilvusGraphVectorStore:
        """异步、并发安全地惰性初始化图向量存储。"""
        # 已初始化时走无锁快速路径。
        if self._graph_vector_store is not None:
            return self._graph_vector_store
        # 首次初始化通过异步锁串行化，防止并发创建多个实例。
        async with self._graph_vector_store_lock:
            # 获锁后再次检查，因为等锁期间可能已由其他协程完成初始化。
            if self._graph_vector_store is None:
                # 构造过程可能包含同步网络 I/O，放到线程池执行。
                self._graph_vector_store = await asyncio.to_thread(MilvusGraphVectorStore)
        # 返回已创建或被其他协程复用的单例。
        return self._graph_vector_store

    @property
    def driver(self):
        return self.connection.driver

    async def get_status(self, kb_id: str, *, tasker: Any = None) -> dict[str, Any]:
        kb = await self._get_milvus_kb(kb_id)
        params = dict(kb.additional_params or {})
        config = params.get(GRAPH_CONFIG_KEY) or {}
        status_values = await asyncio.gather(
            self.chunk_repo.count_by_kb_id(kb_id),
            self.chunk_repo.count_graph_pending_by_kb_id(kb_id),
            self.chunk_repo.count_graph_indexed_by_kb_id(kb_id),
            self.chunk_repo.count_graph_structure_indexed_by_kb_id(kb_id),
            self.chunk_repo.count_graph_extraction_statuses_by_kb_id(kb_id),
            self.graph_repo.count_by_kb_id(kb_id),
            self.graph_repo.count_vector_statuses_by_kb_id(kb_id),
        )
        (
            total_chunks,
            pending_chunks,
            indexed_chunks,
            structured_chunks,
            extraction_counts,
            graph_counts,
            vector_counts,
        ) = status_values
        entity_count, relationship_count = graph_counts

        build_task_status = None
        build_task_progress = 0
        if tasker is not None:
            latest_task = await tasker.find_task_by_payload(
                task_type=GRAPH_TASK_TYPE,
                payload_match={"kb_id": kb_id},
                statuses=None,
            )
            if latest_task and latest_task.status in {"pending", "running"}:
                build_task_status = latest_task.status
                build_task_progress = round(latest_task.progress)
            elif latest_task and latest_task.status == "success":
                build_task_status = "completed"
                build_task_progress = 100
            elif latest_task and latest_task.status in {"failed", "cancelled"}:
                build_task_status = "failed"

        return {
            "kb_id": kb_id,
            "kb_type": kb.kb_type,
            "configured": bool(config),
            "locked": bool(config.get("locked")),
            "config": self._public_config(config),
            "total_chunks": total_chunks,
            "pending_chunks": pending_chunks,
            "indexed_chunks": indexed_chunks,
            "structured_chunks": structured_chunks,
            "extraction_counts": extraction_counts,
            "vector_counts": vector_counts,
            "entity_count": entity_count,
            "relationship_count": relationship_count,
            "build_task_status": build_task_status,
            "build_task_progress": build_task_progress,
        }

    async def configure(
        self,
        kb_id: str,
        extractor_type: str,
        extractor_options: dict[str, Any],
        created_by: str,
    ) -> dict:
        kb = await self._get_milvus_kb(kb_id)
        additional_params = dict(kb.additional_params or {})
        existing_config = additional_params.get(GRAPH_CONFIG_KEY) or {}
        normalized_extractor_type = (extractor_type or "").lower()
        if existing_config.get("locked"):
            existing_extractor_type = (existing_config.get("extractor_type") or "").lower()
            if normalized_extractor_type != existing_extractor_type:
                raise ValueError("图谱抽取器类型已锁定，只能修改模型、Schema 等抽取参数")

        extractor_options = extractor_options or {}
        if normalized_extractor_type == "llm" and extractor_options.get("prompt"):
            raise ValueError("LLM 图谱抽取器不支持自定义完整 Prompt，请使用 schema 配置抽取约束")
        GraphExtractorFactory.create(normalized_extractor_type, extractor_options)
        config = {
            "locked": True,
            "extractor_type": normalized_extractor_type,
            "extractor_options": extractor_options or {},
            "created_at": existing_config.get("created_at") or utc_isoformat(),
            "created_by": existing_config.get("created_by") or created_by,
        }
        if existing_config.get("locked"):
            config["updated_at"] = utc_isoformat()
            config["updated_by"] = created_by
        additional_params[GRAPH_CONFIG_KEY] = config
        await self.kb_repo.update(kb_id, {"additional_params": additional_params})
        return config

    async def get_failed_chunk_samples(self, kb_id: str, limit: int = 10) -> dict[str, Any]:
        await self._get_milvus_kb(kb_id)
        samples = await self.chunk_repo.list_graph_extraction_failed_samples(kb_id, limit)
        return {"kb_id": kb_id, "samples": samples}

    async def build_pending_chunks(self, kb_id: str, *, context=None) -> dict[str, Any]:
        """构建指定知识库中所有待处理 chunk 的图谱（抽取 → 写入 → 向量索引）。

            整体流程：
                1. 拉取 chunk，按"已结构化 / 已有抽取结果 / 需抽取"三类分派；
                2. 抽取 worker 调用抽取器得到实体和三元组；
                3. 写入 worker 落库结构数据，并标记 chunk 结构已索引；
                4. 向量 worker 持续把 pending 的实体/三元组写入向量库；
                5. 全部结构完成且向量队列清空后，标记 chunk 图索引完成。

            Args:
                kb_id: 知识库 ID。
                context: 可选的任务上下文，提供取消检查与进度上报。

            Returns:
                构建结果统计字典（成功数、失败数、剩余数、向量失败数等）。

            Raises:
                RuntimeError: 存在未完成的 chunk、写入失败或向量失败时抛出。
        """

        # 获取并校验 Milvus 知识库
        kb = await self._get_milvus_kb(kb_id)
        # 获取构建期间锁定的配置（构建过程中配置保持不变）
        config = self._get_locked_config(kb.additional_params or {})
        # 生成运行时抽取器选项（剔除 prompt 等不参与运行时的字段）
        extractor_options = self._runtime_extractor_options(config)
        # 通过工厂按抽取器类型创建抽取器实例
        extractor = GraphExtractorFactory.create(config["extractor_type"], extractor_options)
        # 计算抽取并发数（非 LLM 抽取器固定为 1）
        worker_count = self._get_worker_count(config)
        # 统计初始待处理 chunk 数、已完成图索引的 chunk 数
        total_pending = await self.chunk_repo.count_graph_pending_by_kb_id(kb_id)
        initially_indexed = await self.chunk_repo.count_graph_indexed_by_kb_id(kb_id)
        # 各类计数器
        processed = 0            # 成功完成写入的 chunk 数
        extraction_failed = 0    # 抽取失败的 chunk 数
        write_failed = 0         # 写入失败的 chunk 数
        extraction_completed = 0 # 抽取完成数（含成功与失败）
        write_completed = 0      # 写入完成数（含成功与失败）
        active_extractions = 0   # 当前正在抽取的 worker 数
        # 计算每轮分页拉取的 chunk 数量，限制在 [MIN, MAX] 区间
        fetch_size = max(GRAPH_BUILD_FETCH_MIN_SIZE, min(worker_count * 2, GRAPH_BUILD_FETCH_MAX_SIZE))
        # 抽取队列：元素为 chunk 或 None（None 作为结束哨兵）
        extraction_queue: asyncio.Queue[Any | None] = asyncio.Queue(maxsize=max(worker_count * 2, 1))
        # 写入队列：元素为 chunk_id 或 None（None 作为结束哨兵）
        write_queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=max(worker_count * 2, 1))
        # 进度上报停止事件
        reporter_stop = asyncio.Event()
        # 结构（抽取+写入）全部完成事件，供向量 worker 判断是否可以退出
        structure_done = asyncio.Event()
        # 向量 worker 唤醒事件（有新数据或需要收尾时触发）
        vector_wakeup = asyncio.Event()
        # 记录开始时间，用于吞吐和耗时统计
        started_at = time.monotonic()

        logger.info(
            # 记录本次任务的待处理量、抽取并发数和分页大小，便于排查性能问题。
            f"图谱构建开始 kb_id={kb_id} pending={total_pending} "
            f"extraction_concurrency={worker_count} fetch_size={fetch_size}"
        )

        async def put_queue_item(queue: asyncio.Queue, item) -> None:
            """带取消检查的入队：超时轮询，便于及时响应外部取消。"""
            while True:
                # 持续尝试，直到入队成功或取消检查抛出异常。
                # 若上下文支持取消，先检查是否已被取消
                if context is not None:
                    await context.raise_if_cancelled()
                try:
                    # 0.5 秒超时入队，避免长时间阻塞在满队列上
                    await asyncio.wait_for(queue.put(item), timeout=0.5)
                    return
                except TimeoutError:
                    # 超时则继续循环（同时再次检查取消）
                    continue

        async def extraction_worker(worker_index: int) -> None:
            """抽取 worker：从抽取队列取 chunk，调用抽取器，把结果交给写入队列。"""

            # 声明这三个变量来自外层 build_pending_chunks 作用域，需要原地修改
            nonlocal active_extractions, extraction_completed, extraction_failed
            while True:

                # 阻塞等待从抽取队列取出一个 chunk（或 None 哨兵）
                chunk = await extraction_queue.get()
                try:
                    # None 是生产者发送的结束哨兵，表示该 worker 可以退出。
                    if chunk is None:
                        return
                    if context is not None:
                        # 检查任务是否已被取消，取消则抛异常退出
                        await context.raise_if_cancelled()

                    # 活跃抽取数 +1，表示当前 worker 开始处理一个 chunk
                    active_extractions += 1

                    # 记录本次抽取开始时间，用于后面计算耗时
                    extraction_started_at = time.monotonic()
                    try:
                        # 获取并持久化抽取结果；已有结果时会直接复用。
                        await self._get_chunk_extraction_result(kb_id, chunk, extractor)
                        # 抽取成功后只传递 chunk_id，写入 worker 会重新读取最新数据。
                        await put_queue_item(write_queue, chunk.chunk_id)
                    except Exception as exc:
                        # 统计抽取失败，不让单个 chunk 中断其他 worker。
                        extraction_failed += 1
                        logger.error(
                            f"Chunk 图谱抽取失败 kb_id={kb_id} chunk_id={chunk.chunk_id} worker={worker_index}: {exc}"
                        )
                    finally:
                        # 无论成功失败都恢复活跃数，并累加抽取完成数。
                        active_extractions -= 1
                        extraction_completed += 1
                        logger.debug(
                            f"Chunk 图谱抽取结束 kb_id={kb_id} chunk_id={chunk.chunk_id} "
                            f"worker={worker_index} duration={time.monotonic() - extraction_started_at:.2f}s"
                        )
                finally:
                    # 与每次 queue.get 配对，维护队列未完成任务计数。
                    extraction_queue.task_done()

        async def write_worker() -> None:
            """写入 worker：串行把抽取结果写入 Neo4j/关系库，并触发向量索引。"""
            # 声明要修改外层的写入统计计数器。
            nonlocal processed, write_failed, write_completed
            while True:
                # 等待一个待写入 chunk_id，None 表示不再有新任务。
                chunk_id = await write_queue.get()
                try:
                    # 收到哨兵后结束唯一的写入 worker。
                    if chunk_id is None:
                        return
                    # 在执行数据库写入前响应外部取消。
                    if context is not None:
                        await context.raise_if_cancelled()
                    # 按 ID 重新查询 chunk，确保读到抽取 worker 刚持久化的结果。
                    chunk = await self.chunk_repo.get_by_chunk_id(chunk_id)
                    # chunk 被并发删除或数据异常时转入写入失败统计。
                    if chunk is None:
                        raise ValueError(f"图谱写入找不到 chunk: {chunk_id}")
                    # 复用已持久化的抽取结果；如结果意外缺失，该方法会重新抽取。
                    extraction_result = await self._get_chunk_extraction_result(kb_id, chunk, extractor)
                    # 记录结构写入起始时间。
                    write_started_at = time.monotonic()
                    # Neo4j 驱动写入是同步 I/O，放到线程池避免阻塞事件循环。
                    entities, triples = await asyncio.to_thread(
                        self.write_chunk_graph,
                        kb_id,
                        chunk,
                        extraction_result,
                    )
                    # 将实体和三元组的标准化记录 upsert 到图谱业务表。
                    await self.graph_repo.upsert_chunk_graph(
                        kb_id=kb_id,
                        file_id=chunk.file_id,
                        chunk_id=chunk.chunk_id,
                        entities=entities,
                        triples=triples,
                    )
                    # 标记 chunk 的图结构已建立，同时记录关联的实体 ID。
                    await self.chunk_repo.mark_graph_structure_indexed(
                        chunk.chunk_id,
                        ent_ids=[entity["entity_id"] for entity in entities],
                    )
                    # 唤醒向量 worker，使新产生的 pending 记录尽快被索引。
                    vector_wakeup.set()
                    # 结构写入全部成功后计为已处理。
                    processed += 1
                    logger.debug(
                        f"Chunk 图谱写入结束 kb_id={kb_id} chunk_id={chunk.chunk_id} "
                        f"entities={len(entities)} triples={len(triples)} "
                        f"duration={time.monotonic() - write_started_at:.2f}s"
                    )
                except Exception as exc:
                    # 隔离单个 chunk 的写入异常，让后续 chunk 继续执行。
                    write_failed += 1
                    logger.error(f"Chunk 图谱写入失败 kb_id={kb_id} chunk_id={chunk_id}: {exc}")
                finally:
                    # 哨兵不是真实任务，仅对真实 chunk 累加写入完成数。
                    if chunk_id is not None:
                        write_completed += 1
                    # 与 write_queue.get 配对，更新队列任务计数。
                    write_queue.task_done()

        async def index_vector_batch(record_type: str) -> int:
            """领取并索引一批指定类型的图记录，返回本次领取数量。"""
            # 以租约锁方式领取 pending 记录，避免多个任务重复处理同一批数据。
            lock_token, records = await self.graph_repo.claim_vector_records(
                kb_id=kb_id,
                record_type=record_type,
                limit=GRAPH_VECTOR_BATCH_SIZE,
                lease_seconds=GRAPH_VECTOR_LEASE_SECONDS,
            )
            # 当前类型没有可领取记录，返回 0 供 worker 判断是否空闲。
            if not records:
                return 0
            # 缓存业务主键，后续用它们批量更新索引状态。
            record_ids = [record["id"] for record in records]
            try:
                # 惰性获取 Milvus 图向量存储实例。
                graph_vector_store = await self.get_graph_vector_store()
                # 根据知识库的 embedding 配置生成向量并 upsert 记录。
                await graph_vector_store.upsert_graph_records(
                    kb_id=kb_id,
                    embedding_model_spec=kb.embedding_model_spec,
                    record_type=record_type,
                    records=records,
                )
                # Milvus 写入成功后，将本批业务记录标记为 indexed。
                await self.graph_repo.mark_vector_records_indexed(
                    record_type=record_type,
                    record_ids=record_ids,
                    lock_token=lock_token,
                )
            except asyncio.CancelledError as exc:
                # 任务取消时先释放租约并记录失败原因，再传播取消异常。
                await self.graph_repo.mark_vector_records_failed(
                    record_type=record_type,
                    record_ids=record_ids,
                    lock_token=lock_token,
                    error=str(exc) or "cancelled",
                )
                raise
            except Exception as exc:
                # 普通异常只将本批记录标记失败，由最终统计决定任务结果。
                await self.graph_repo.mark_vector_records_failed(
                    record_type=record_type,
                    record_ids=record_ids,
                    lock_token=lock_token,
                    error=str(exc),
                )
                logger.error(f"图谱向量索引失败 kb_id={kb_id} type={record_type} count={len(records)}: {exc}")
            # 返回领取数而非成功数，只要处理过数据就继续快速轮询。
            return len(records)

        async def vector_worker() -> None:
            """持续消费实体/三元组向量任务，直到结构写入和向量队列都完成。"""
            while True:
                # 每轮处理前检查外部取消信号。
                if context is not None:
                    await context.raise_if_cancelled()
                # 实体和三元组两类向量互不依赖，并发索引各一批。
                entity_count, triple_count = await asyncio.gather(
                    index_vector_batch("entity"),
                    index_vector_batch("triple"),
                )
                # 只要本轮领取到数据，就尝试完结已满足条件的 chunk 并立即处理下一批。
                if entity_count or triple_count:
                    await self.graph_repo.finalize_graph_indexed_chunks(kb_id)
                    continue

                # 空闲轮次查询整个知识库的向量状态分布。
                vector_counts = await self.graph_repo.count_vector_statuses_by_kb_id(kb_id)
                # 仅当上游结构写入已结束，且没有 pending/processing 向量时退出。
                if structure_done.is_set() and not vector_counts["pending"] and not vector_counts["processing"]:
                    # 退出前最后完结一次 chunk 图索引状态。
                    await self.graph_repo.finalize_graph_indexed_chunks(kb_id)
                    return
                # 清除旧唤醒信号，等待上游新数据或定时重试。
                vector_wakeup.clear()
                try:
                    # 最多等待 1 秒，避免唤醒信号丢失导致永久休眠。
                    await asyncio.wait_for(vector_wakeup.wait(), timeout=1.0)
                except TimeoutError:
                    # 超时本身是正常轮询机制，不需要报错。
                    pass
                # 被新数据唤醒时短暂合并写入，以提高向量批量利用率。
                if vector_wakeup.is_set():
                    await asyncio.sleep(GRAPH_VECTOR_FLUSH_INTERVAL_SECONDS)

        async def report_progress() -> None:
            """定时记录构建指标，并向可选的任务上下文上报进度。"""
            while True:
                try:
                    # 等待停止信号，或在日志间隔到期后执行一次上报。
                    await asyncio.wait_for(reporter_stop.wait(), timeout=GRAPH_BUILD_LOG_INTERVAL_SECONDS)
                except TimeoutError:
                    # 定时超时代表进入本轮正常上报。
                    pass

                # 用极小正数作为下限，避免任务刚启动时计算吞吐量除零。
                elapsed = max(time.monotonic() - started_at, 0.001)
                # 计算从任务启动至今的平均抽取吞吐。
                extraction_rate = extraction_completed / elapsed
                # 读取实时向量状态，用于日志和前端进度。
                vector_counts = await self.graph_repo.count_vector_statuses_by_kb_id(kb_id)
                # 组合当前各阶段计数和吞吐信息。
                message = (
                    f"图谱构建：抽取 {extraction_completed}/{total_pending} "
                    f"(活跃 {active_extractions}/{worker_count})，写入 {write_completed}/{total_pending}，"
                    f"向量待处理 {vector_counts['pending'] + vector_counts['processing']}，"
                    f"向量失败 {vector_counts['failed']}，抽取失败 {extraction_failed}，"
                    f"写入失败 {write_failed}，抽取吞吐 {extraction_rate:.2f} chunk/s"
                )
                # 输出周期性 INFO 汇总日志。
                logger.info(f"kb_id={kb_id} {message}")
                # 仅在任务管理器提供上下文时计算和上报百分比。
                if context is not None:
                    # 抽取阶段占总进度 40%。
                    extraction_progress = extraction_completed / max(total_pending, 1) * 40.0
                    # 结构写入阶段占总进度 20%。
                    structure_progress = write_completed / max(total_pending, 1) * 20.0
                    # 获取当前已完成全部图索引的 chunk 总数。
                    indexed_chunks = await self.chunk_repo.count_graph_indexed_by_kb_id(kb_id)
                    # 扣除任务开始前已索引的数量，只统计本次新增。
                    newly_indexed = max(indexed_chunks - initially_indexed, 0)
                    # 向量完结阶段占总进度 35%，另保留启动的 5%。
                    vector_progress = newly_indexed / max(total_pending, 1) * 35.0
                    # 上报最多 100% 的加权进度和同步文案。
                    await context.set_progress(
                        5.0 + min(extraction_progress + structure_progress + vector_progress, 95.0), message
                    )
                # 收到停止信号后，在完成最后一次日志/进度上报后退出。
                if reporter_stop.is_set():
                    return

        # 按配置的并发数创建抽取 worker，任务名用于日志和调试定位。
        extraction_workers = [
            asyncio.create_task(extraction_worker(index + 1), name=f"graph-extractor-{index + 1}")
            for index in range(worker_count)
        ]
        # 只创建一个写入 worker，避免并发更新同一图结构时产生竞争。
        writer_task = asyncio.create_task(write_worker(), name="graph-writer")
        # 创建独立向量 worker，与抽取/结构写入形成流水线。
        vector_task = asyncio.create_task(vector_worker(), name="graph-vector-indexer")
        # 创建独立进度上报任务。
        reporter_task = asyncio.create_task(report_progress(), name="graph-progress-reporter")

        try:
            # 从最小主键之前开始游标分页。
            after_id = 0
            while True:
                # 每次读取新一页前检查取消，避免继续生产队列任务。
                if context is not None:
                    await context.raise_if_cancelled()
                # 按递增 ID 游标获取一页待建图 chunk，避免 offset 分页漂移。
                chunks = await self.chunk_repo.list_graph_pending_by_kb_id(
                    kb_id,
                    fetch_size,
                    after_id=after_id,
                )
                # 空页表示已经遍历完所有待处理 chunk。
                if not chunks:
                    break
                for chunk in chunks:
                    # 每次更新游标，下一页从当前 chunk 之后开始。
                    after_id = chunk.id
                    # 已完成图结构的 chunk 无需重复抽取/写入，只需唤醒向量收尾。
                    if getattr(chunk, "graph_structure_indexed", False):
                        # 该 chunk 在抽取和写入两阶段都视为已完成。
                        extraction_completed += 1
                        write_completed += 1
                        vector_wakeup.set()
                    # 已有抽取结果但未写结构时，直接进入写入队列。
                    elif chunk.extraction_result:
                        extraction_completed += 1
                        await put_queue_item(write_queue, chunk.chunk_id)
                    else:
                        # 既无结构也无抽取结果时，从抽取阶段开始处理。
                        await put_queue_item(extraction_queue, chunk)

            # 生产者遍历完成后，为每个抽取 worker 投递一个结束哨兵。
            for _ in extraction_workers:
                await put_queue_item(extraction_queue, None)
            # 等待所有抽取 worker 处理完已入队数据并退出。
            await asyncio.gather(*extraction_workers)
            # 此时不会再产生写入任务，向写入 worker 发送结束哨兵。
            await put_queue_item(write_queue, None)
            # 等待写入队列中的真实任务全部落库。
            await writer_task
            # 通知向量 worker：上游结构数据已不会再增加。
            structure_done.set()
            # 主动唤醒可能正在等待的向量 worker 进行最后收尾。
            vector_wakeup.set()
            # 等待向量 pending/processing 记录清空。
            await vector_task
        except BaseException:
            # 包括取消在内的任意异常都要取消其余后台任务，防止泄漏。
            for task in [*extraction_workers, writer_task, vector_task]:
                task.cancel()
            # 回收已取消任务；收集异常以免覆盖原始异常。
            await asyncio.gather(*extraction_workers, writer_task, vector_task, return_exceptions=True)
            # 将原始异常继续上抛给调用方。
            raise
        finally:
            # 无论主流程成功或失败，都通知进度上报任务退出。
            reporter_stop.set()
            # 回收上报任务，忽略其收尾异常以保留主流程结果。
            await asyncio.gather(reporter_task, return_exceptions=True)

        # 主流程结束后重新查询实际未完成 chunk 数。
        remaining = await self.chunk_repo.count_graph_pending_by_kb_id(kb_id)
        # 查询抽取状态分布，用于区分已明确失败和意外未完成。
        extraction_counts = await self.chunk_repo.count_graph_extraction_statuses_by_kb_id(kb_id)
        # 查询向量状态分布，用于最终成功判定。
        vector_counts = await self.graph_repo.count_vector_statuses_by_kb_id(kb_id)
        logger.info(
            f"图谱构建结束 kb_id={kb_id} success={processed} extraction_failed={extraction_failed} "
            f"write_failed={write_failed} remaining={remaining} "
            f"duration={time.monotonic() - started_at:.2f}s"
        )
        # remaining 包含已明确抽取失败的 chunk，扣除后才是意外中断的数量。
        incomplete = max(remaining - extraction_counts["failed"], 0)
        # 组装对调用方可见的任务统计结果。
        result = {
            "kb_id": kb_id,
            "success": max(total_pending - remaining, 0),
            "failed": extraction_failed + write_failed,
            "extraction_failed": extraction_failed,
            "write_failed": write_failed,
            "remaining": remaining,
            "vector_failed": vector_counts["failed"],
        }
        # 意外未完成、写入失败或向量失败会使整个构建任务失败。
        if incomplete or write_failed or vector_counts["failed"]:
            raise RuntimeError(
                f"图谱构建执行异常：chunk_incomplete={incomplete}, "
                f"write_failed={write_failed}, vector_failed={vector_counts['failed']}"
            )
        # 只有不存在上述未完成项时才返回成功结果。
        return result

    @staticmethod
    def _get_worker_count(config: dict[str, Any]) -> int:
        """从锁定配置中计算抽取 worker 数，并把结果约束到安全范围。"""
        # 只有 LLM 抽取器支持多 worker，其他抽取器统一串行执行。
        if (config.get("extractor_type") or "").lower() != "llm":
            return 1
        try:
            # 将用户配置转成整数；空值按 1 处理。
            worker_count = int((config.get("extractor_options") or {}).get("concurrency_count") or 1)
        except (TypeError, ValueError):
            # 非法类型或非数字字符串回退为单 worker。
            return 1
        # 下限为 1，上限为 1000，避免无效或过大的并发配置。
        return max(1, min(worker_count, 1000))

    @staticmethod
    def _runtime_extractor_options(config: dict[str, Any]) -> dict[str, Any]:
        """返回可传给抽取器的运行时选项副本。"""
        # 复制嵌套配置，避免删除字段时修改知识库的原始配置。
        options = dict(config.get("extractor_options") or {})
        # LLM 抽取器不允许运行时自定义完整 prompt，因此显式剔除。
        options.pop("prompt", None)
        # 返回清理后的独立选项字典。
        return options

    async def _get_chunk_extraction_result(self, kb_id: str, chunk, extractor: GraphExtractor) -> dict[str, Any]:
        """复用或重试生成 chunk 抽取结果，并持久化标准化后的数据。"""
        # 记住具体抽取器类型，作为结果标准化的元数据。
        extractor_type = extractor.extractor_type
        # chunk 已有持久化结果时，仅做兼容性标准化，不再请求抽取器。
        if chunk.extraction_result:
            return normalize_extraction_result(chunk.extraction_result, extractor_type)

        # 读取上一次抽取的详细状态；老数据没有字段时按空字典处理。
        details = getattr(chunk, "graph_extraction_details", None) or {}
        # 重试之前把历史 failed 状态改回 pending，使状态与本次执行一致。
        if details.get("status") == "failed":
            await self.chunk_repo.mark_graph_extraction_pending(chunk.chunk_id)

        # 组装 chunk 上下文，供抽取器做追踪、提示或日志记录。
        metadata = {
            "kb_id": kb_id,
            "chunk_id": chunk.chunk_id,
            "file_id": chunk.file_id,
            "chunk_index": chunk.chunk_index,
        }
        # 在最大尝试次数内执行抽取，attempt 从 1 开始便于持久化和日志展示。
        for attempt in range(1, GRAPH_EXTRACTION_MAX_ATTEMPTS + 1):
            try:
                # 对 chunk 原文调用抽取器，传入追踪元数据。
                extraction_result = await extractor.extract(chunk.content, chunk_metadata=metadata)
                # 把不同抽取器的输出统一为实体/关系标准结构。
                normalized_result = normalize_extraction_result(extraction_result, extractor_type)
                # 持久化标准结果及当前尝试次数，供写入 worker 复用。
                await self.chunk_repo.update_extraction_result(chunk.chunk_id, normalized_result, attempt)
                # 抽取和持久化均成功后立即返回。
                return normalized_result
            except Exception as exc:
                # 最后一次仍失败时，持久化 failed 状态和错误文本。
                if attempt >= GRAPH_EXTRACTION_MAX_ATTEMPTS:
                    await self.chunk_repo.mark_graph_extraction_failed(chunk.chunk_id, attempt, str(exc))
                    # 将最终异常交给抽取 worker 统计和记录。
                    raise
                # 根据当前尝试序号取对应的退避时间。
                delay = GRAPH_EXTRACTION_RETRY_DELAYS_SECONDS[attempt - 1]
                logger.warning(
                    f"Chunk 图谱抽取重试 kb_id={kb_id} chunk_id={chunk.chunk_id} "
                    f"attempt={attempt}/{GRAPH_EXTRACTION_MAX_ATTEMPTS} delay={delay:.1f}s: {exc}"
                )
                # 异步等待退避时间，不阻塞其他 worker。
                await asyncio.sleep(delay)

        # 理论上 for 循环总会返回或抛异常，此处用于防御不可达状态。
        raise RuntimeError(f"Chunk 图谱抽取未返回结果: {chunk.chunk_id}")

    def write_chunk_graph(
        self,
        kb_id: str,
        chunk,
        normalized_result: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """将单个 chunk 的抽取结果写入 Neo4j。"""
        # 将知识库 ID 转成可安全用于 Cypher 的 Neo4j 标签。
        label = safe_neo4j_label(kb_id)
        # 将标准化抽取结果转成图写入所需的 payload。
        graph_payload = build_graph_payload(normalized_result)
        # 读取抽取器类型，缺失时用 unknown 保持字段完整。
        relation_extractor_type = graph_payload["metadata"].get("extractor_type", "unknown")
        # 分别取出 payload 中的实体和关系列表。
        entities = graph_payload["entities"]
        relations = graph_payload["relations"]
        # 建立抽取结果局部实体 ID 到实体的索引，供关系端点查找。
        entity_by_id = {entity["id"]: entity for entity in entities}
        # 构造用于业务表和向量库的标准实体记录。
        entity_records = self._build_entity_records(kb_id, entities)
        # 按相同顺序把局部实体 ID 映射到标准实体记录。
        entity_record_by_local_id = {
            entity["id"]: record for entity, record in zip(entities, entity_records, strict=True)
        }
        # 利用实体映射构造去重后的标准三元组记录。
        triple_records = self._build_triple_records(kb_id, relations, entity_record_by_local_id, graph_payload)
        # Neo4j Chunk 节点只保留前 300 个字符用于预览，空内容按空字符串处理。
        content_preview = (chunk.content or "")[:300]

        # 预构建 Cypher 模板（同一 chunk 内复用）
        merge_chunk_cypher = cypher_merge_chunk(label)
        merge_entity_cypher = cypher_merge_entity_mention(label)
        merge_relation_cypher = cypher_merge_relation(label)

        def query(tx):
            """在同一 Neo4j 写事务中合并 chunk、实体及关系。"""
            # 1. MERGE Chunk 节点
            tx.run(
                merge_chunk_cypher,
                chunk_id=chunk.chunk_id,
                file_id=chunk.file_id,
                kb_id=kb_id,
                chunk_index=chunk.chunk_index,
                content_preview=content_preview,
                start_char_pos=chunk.start_char_pos,
                end_char_pos=chunk.end_char_pos,
            )

            # 2. MERGE Entity 节点 + Chunk→Entity (MENTIONS)
            for entity in entities:
                # 根据抽取结果的局部 ID 取对应的稳定业务 ID 和归一化字段。
                entity_record = entity_record_by_local_id[entity["id"]]
                tx.run(
                    merge_entity_cypher,
                    chunk_id=chunk.chunk_id,
                    file_id=chunk.file_id,
                    kb_id=kb_id,
                    entity_id=entity_record["entity_id"],
                    normalized_name=normalize_entity_name(entity["text"]),
                    entity_label=entity.get("label") or "Entity",
                    name=entity["text"],
                    attributes=json.dumps(entity.get("attributes") or [], ensure_ascii=False),
                )

            # 3. MERGE Entity→Entity (RELATION) 边
            for relation in relations:
                # 将关系的局部源/目标 ID 解析为原始实体。
                source = entity_by_id[relation["source"]]
                target = entity_by_id[relation["target"]]
                # 取源/目标的标准实体记录，用于生成稳定三元组 ID。
                source_record = entity_record_by_local_id[relation["source"]]
                target_record = entity_record_by_local_id[relation["target"]]
                # 缺失关系标签时使用通用 RELATED_TO。
                relation_type = relation.get("label") or "RELATED_TO"
                # 根据知识库、端点名称/类型和关系类型计算确定性 ID。
                triple_id = compute_triple_id(
                    kb_id,
                    source_record["normalized_name"],
                    source_record["label"],
                    relation_type,
                    target_record["normalized_name"],
                    target_record["label"],
                )
                # 使用预构建的 Cypher 合并关系边及其来源元数据。
                tx.run(
                    merge_relation_cypher,
                    kb_id=kb_id,
                    chunk_id=chunk.chunk_id,
                    file_id=chunk.file_id,
                    source_name=normalize_entity_name(source["text"]),
                    source_label=source.get("label") or "Entity",
                    target_name=normalize_entity_name(target["text"]),
                    target_label=target.get("label") or "Entity",
                    relation_type=relation_type,
                    triple_id=triple_id,
                    text=relation["text"],
                    extractor_type=relation_extractor_type,
                )

        # 把回调交给统一的 Neo4j 写事务封装执行。
        neo4j_write(self.driver, query)
        # 返回标准记录，供调用方同步到业务表并后续向量化。
        return entity_records, triple_records

    def _build_entity_records(self, kb_id: str, entities: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """将抽取实体转换为可持久化、可向量化的标准记录。"""
        # 按输入顺序收集记录，以便调用方通过 zip 保持局部 ID 对应关系。
        records = []
        for entity in entities:
            # 抽取器未给出类型时统一使用 Entity。
            label = entity.get("label") or "Entity"
            # 对实体文本做归一化，使大小写/空白差异不会产生不同实体。
            normalized_name = normalize_entity_name(entity["text"])
            # 结合知识库、归一化名称和类型计算稳定实体 ID。
            entity_id = compute_entity_id(kb_id, normalized_name, label)
            # 同时保留原始名称/属性与用于 embedding 的 content。
            records.append(
                {
                    "entity_id": entity_id,
                    "kb_id": kb_id,
                    "normalized_name": normalized_name,
                    "label": label,
                    "name": entity["text"],
                    "attributes": entity.get("attributes") or [],
                    "content": normalized_name,
                }
            )
        # 返回与输入 entities 等长且同序的记录列表。
        return records

    def _build_triple_records(
        self,
        kb_id: str,
        relations: list[dict[str, Any]],
        entity_record_by_local_id: dict[str, dict[str, Any]],
        graph_payload: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """将抽取关系转换为去重后的标准三元组记录。"""
        # 收集最终输出的三元组记录。
        records = []
        # 记录已生成的稳定 ID，用于去除当前 chunk 内重复关系。
        seen_triple_ids: set[str] = set()
        # 从 payload 元数据中读取抽取器类型，缺失时使用 unknown。
        extractor_type = graph_payload["metadata"].get("extractor_type", "unknown")
        for relation in relations:
            # 将关系的局部源/目标 ID 映射到标准实体记录。
            source_record = entity_record_by_local_id[relation["source"]]
            target_record = entity_record_by_local_id[relation["target"]]
            # 关系类型缺失时回退到通用 RELATED_TO。
            relation_type = relation.get("label") or "RELATED_TO"
            # 用归一化端点和关系类型生成可跨 chunk 复用的确定性 ID。
            triple_id = compute_triple_id(
                kb_id,
                source_record["normalized_name"],
                source_record["label"],
                relation_type,
                target_record["normalized_name"],
                target_record["label"],
            )
            # 相同三元组在当前输入中已出现时跳过，避免重复记录。
            if triple_id in seen_triple_ids:
                continue
            # 将新 ID 加入已见集合。
            seen_triple_ids.add(triple_id)
            # 生成适合 embedding 的简洁“源实体 → 关系 → 目标实体”文本。
            content = f"{source_record['normalized_name']} → {relation_type} → {target_record['normalized_name']}"
            # 保存端点 ID、关系类型、向量文本、原始证据文本和抽取器信息。
            records.append(
                {
                    "triple_id": triple_id,
                    "kb_id": kb_id,
                    "source_entity_id": source_record["entity_id"],
                    "target_entity_id": target_record["entity_id"],
                    "relation_type": relation_type,
                    "content": content,
                    "text": relation["text"],
                    "extractor_type": extractor_type,
                }
            )
        # 返回当前 chunk 内已去重的三元组记录。
        return records

    async def reset(self, kb_id: str, *, clear_extraction_result: bool, clear_config: bool) -> dict[str, Any]:
        kb = await self._get_milvus_kb(kb_id)
        await asyncio.to_thread(self.delete_graph, kb_id)
        await self.graph_repo.delete_by_kb_id(kb_id)
        reset_chunks = await self.chunk_repo.reset_graph_state_by_kb_id(kb_id, clear_extraction_result)
        if clear_config:
            additional_params = dict(kb.additional_params or {})
            additional_params.pop(GRAPH_CONFIG_KEY, None)
            await self.kb_repo.update(kb_id, {"additional_params": additional_params})
        return {
            "message": "图谱构建状态已重置",
            "status": "success",
            "reset_chunks": reset_chunks,
            "clear_extraction_result": clear_extraction_result,
            "clear_config": clear_config,
        }

    async def reconcile_vectors(self, kb_id: str, *, all_vectors: bool) -> dict[str, Any]:
        """对账/校准指定知识库的向量数据。

            Args:
                kb_id: 知识库 ID。
                all_vectors: 是否全量处理。True 表示全量重建/清空；
                    False 表示仅处理失败记录。

            Returns:
                包含 kb_id、mode、reset_records 的结果字典。
        """
         # 获取/校验 Milvus 知识库
        await self._get_milvus_kb(kb_id)
         # 调用图存储仓库的对账方法，重置向量记录
        reset_records = await self.graph_repo.reconcile_vector_records(kb_id, all_vectors=all_vectors)

        # 全量模式下，额外删除该知识库的图集合
        if all_vectors:
            # 获取图向量存储实例
            graph_vector_store = await self.get_graph_vector_store()
            # 在线程池中执行同步删除方法，避免阻塞事件循环
            await asyncio.to_thread(graph_vector_store.drop_graph_collections, kb_id)
        return {
            "kb_id": kb_id,
            "mode": "all_vectors" if all_vectors else "failed",
            "reset_records": reset_records,
        }

    def delete_graph(self, kb_id: str) -> None:
        label = safe_neo4j_label(kb_id)

        def query(tx):
            tx.run(f"MATCH (n:MilvusKB:`{label}`) DETACH DELETE n")

        neo4j_write(self.driver, query)
        self.graph_vector_store.drop_graph_collections(kb_id)

    async def delete_file_graph(self, kb_id: str, file_id: str) -> None:
        orphan_entity_ids, orphan_triple_ids = await self.graph_repo.delete_file_references(file_id)
        await self.graph_vector_store.delete_graph_records(
            kb_id,
            entity_ids=orphan_entity_ids,
            triple_ids=orphan_triple_ids,
        )
        await asyncio.to_thread(self._delete_file_graph_from_neo4j, kb_id, file_id)

    def _delete_file_graph_from_neo4j(self, kb_id: str, file_id: str) -> None:
        label = safe_neo4j_label(kb_id)

        def query(tx):
            tx.run(
                f"""
                MATCH (:Entity:MilvusKB:`{label}`)-[r:RELATION {{kb_id: $kb_id, file_id: $file_id}}]->
                    (:Entity:MilvusKB:`{label}`)
                DELETE r
                """,
                kb_id=kb_id,
                file_id=file_id,
            )
            tx.run(
                f"""
                MATCH (:Chunk:MilvusKB:`{label}` {{kb_id: $kb_id, file_id: $file_id}})-[m:MENTIONS]->
                    (e:Entity:MilvusKB:`{label}`)
                DELETE m
                WITH DISTINCT e
                WHERE NOT ()-[:MENTIONS]->(e)
                DETACH DELETE e
                """,
                kb_id=kb_id,
                file_id=file_id,
            )
            tx.run(
                f"""
                MATCH (c:Chunk:MilvusKB:`{label}` {{kb_id: $kb_id, file_id: $file_id}})
                DETACH DELETE c
                """,
                kb_id=kb_id,
                file_id=file_id,
            )

        neo4j_write(self.driver, query)

    async def query_nodes(
        self,
        kb_id: str | None = None,
        *,
        keyword: str = "",
        max_depth: int = 1,
        max_nodes: int = 50,
        exclude_chunk: bool = False,
    ) -> dict[str, Any]:
        effective_kb_id = kb_id or self.kb_id
        if not effective_kb_id:
            return {"nodes": [], "edges": []}

        label = safe_neo4j_label(effective_kb_id)
        limit = max_nodes
        try:
            return await _run_neo4j_query_io(
                self._query_nodes_sync,
                effective_kb_id,
                label,
                keyword,
                limit,
                max_depth,
                exclude_chunk,
            )
        except Exception as e:
            logger.error(f"Milvus graph query failed: {e}")
            return {"nodes": [], "edges": []}

    def _query_nodes_sync(
        self,
        kb_id: str,
        label: str,
        keyword: str,
        limit: int,
        max_depth: int,
        exclude_chunk: bool,
    ) -> dict[str, Any]:
        """
            同步查询 Neo4j 节点，可选扩展到指定深度的子图，并返回统一格式的结果。

            :param kb_id: 知识库 ID，用于限定查询范围并过滤最终结果。
            :param label: 节点标签（Neo4j label），指定要查询哪类节点。
            :param keyword: 关键字，用于模糊匹配节点名称/属性。
            :param limit: 返回节点数量上限。
            :param max_depth: 子图扩展的最大深度；0 表示不扩展子图，仅查询节点；
                            大于 0 时会在方法内部限制为不超过 3。
            :param exclude_chunk: 是否排除 chunk 类型的节点。
            :return: 统一格式的结果字典，通常包含 "nodes" 和 "edges" 两个键。
        """

        # 打开 Neo4j 驱动会话（同步方式）
        with self.driver.session() as session:
            # 构造 Cypher 查询参数，先放入关键字和数量上限
            query_params: dict[str, Any] = {
                "keyword": keyword,
                "limit": limit,
            }
            # 如果 max_depth > 0，说明需要扩展子图
            if max_depth > 0:
                # 限制最大深度不超过 3，避免查询爆炸
                max_depth = min(max_depth, 3)
                # 为子图路径设置一个放宽的 path_limit（至少为 limit，取 limit*10）
                # 因为子图扩展会带来更多中间节点/路径，需要更大的中间结果上限
                query_params["path_limit"] = max(limit, 1) * 10
            # 执行 Cypher 查询（查询语句由 _build_query 根据参数动态构建）
            result = session.run(
                self._build_query(label, keyword, limit, max_depth, exclude_chunk),
                **query_params,
            )
            # 如果不扩展子图（max_depth <= 0），直接处理普通节点结果
            if max_depth <= 0:
                return self._process_query_result(result, limit, kb_id, exclude_chunk)
            # 扩展子图场景下，查询应返回单条聚合记录（包含 nodes 和 edges）
            record = result.single()
            if not record:
                return {"nodes": [], "edges": []}
            # 处理子图记录，转换成统一的结果字典（nodes + edges）
            return self._process_subgraph_record(record, limit, kb_id)

    async def query_seed_subgraph(
        self,
        kb_id: str,
        *,
        entity_ids: list[str],
        max_nodes: int,
    ) -> dict[str, Any]:
        if not entity_ids:
            return {"nodes": [], "edges": []}
        seed_entity_ids = list(dict.fromkeys(entity_ids))
        label = safe_neo4j_label(kb_id)
        cypher = f"""
        MATCH (seed:Entity:MilvusKB:`{label}`)
        WHERE seed.entity_id IN $entity_ids
        MATCH p = (seed)-[*1..2]-(n:MilvusKB:`{label}`)
        WITH p LIMIT $path_limit
        WITH collect(p) AS paths
        UNWIND paths AS node_path
        UNWIND nodes(node_path) AS node
        WITH paths, collect(DISTINCT node) AS graph_nodes
        UNWIND paths AS rel_path
        UNWIND relationships(rel_path) AS rel
        RETURN graph_nodes AS nodes, collect(DISTINCT rel) AS edges
        """
        try:
            return await _run_neo4j_query_io(
                self._query_seed_subgraph_sync,
                kb_id,
                cypher,
                seed_entity_ids,
                max_nodes,
            )
        except Exception as e:
            logger.error(f"Milvus seed subgraph query failed: {e}")
            return {"nodes": [], "edges": []}

    def _query_seed_subgraph_sync(
        self,
        kb_id: str,
        cypher: str,
        entity_ids: list[str],
        max_nodes: int,
    ) -> dict[str, Any]:
        with self.driver.session() as session:
            record = session.run(
                cypher,
                entity_ids=entity_ids,
                path_limit=max(max_nodes, 1) * 4,
            ).single()
            if not record:
                return {"nodes": [], "edges": []}
            return self._process_subgraph_record(record, max_nodes, kb_id)

    async def query_and_rank_chunks_by_ppr(
        self,
        kb_id: str,
        seed_weights: dict[str, float],
        *,
        max_nodes: int,
        top_k: int,
        damping: float,
    ) -> list[tuple[str, float]]:
        """查询种子实体附近的子图，并按个性化 PageRank 排序其中的 Chunk。

        ``seed_weights`` 的键是实体 ID，值是归一化前后的种子权重；返回值为
        ``(chunk_id, ppr_score)`` 列表，按分数降序排列并截断至 ``top_k``。
        ``max_nodes`` 限制参与计算的子图规模，防止大知识库查询占用过多资源。
        """
        if not seed_weights:
            return []
        # 只拉取种子实体两跳范围内的相关节点，避免对完整知识图谱执行 PPR。
        subgraph = await self.query_seed_subgraph(
            kb_id,
            entity_ids=list(seed_weights.keys()),
            max_nodes=max_nodes,
        )
        return self.rank_chunks_by_ppr(subgraph, seed_weights, top_k=top_k, damping=damping)

    @staticmethod
    def rank_chunks_by_ppr(
        subgraph: dict[str, Any],
        seed_weights: dict[str, float],
        *,
        top_k: int,
        damping: float,
    ) -> list[tuple[str, float]]:
        """在内存子图上运行 PPR，并仅输出 Chunk 节点的得分。"""
        nodes = subgraph.get("nodes") or []
        edges = subgraph.get("edges") or []
        if not nodes:
            return []

        import networkx as nx

        node_ids = [node["id"] for node in nodes]
        index_by_id = {node_id: index for index, node_id in enumerate(node_ids)}
        edge_indices = [
            (index_by_id[edge["source_id"]], index_by_id[edge["target_id"]])
            for edge in edges
            if edge.get("source_id") in index_by_id and edge.get("target_id") in index_by_id
        ]
        if not edge_indices:
            return []

        # networkx 节点 id 直接用节点索引（与 igraph 的 reset 向量语义对齐）。
        graph = nx.Graph()
        graph.add_nodes_from(range(len(nodes)))
        graph.add_edges_from(edge_indices)
        reset = [0.0] * len(nodes)
        chunk_node_indexes: list[tuple[int, str]] = []
        for index, node in enumerate(nodes):
            properties = node.get("properties") or {}
            # Chunk 只作为最终候选，不作为随机游走的重启位置。
            if node.get("type") == "Chunk" and properties.get("chunk_id"):
                chunk_node_indexes.append((index, properties["chunk_id"]))
                continue
            # 只有调用方提供权重的实体才获得 personalization 概率。
            entity_id = properties.get("entity_id")
            if entity_id in seed_weights:
                reset[index] = seed_weights[entity_id]

        reset_total = sum(reset)
        if reset_total <= 0 or not chunk_node_indexes:
            return []
        reset = [value / reset_total for value in reset]
        # networkx 的 personalization 必须覆盖全部节点（缺节点会抛错），0 值节点贡献为 0；
        # 默认 dangling=None 时跳转分布使用 personalization，与 igraph 的 reset 语义一致。
        personalization = {index: value for index, value in enumerate(reset)}
        scores = nx.pagerank(graph, alpha=min(max(damping, 0.1), 0.99), personalization=personalization)
        ranked = sorted(
            ((chunk_id, float(scores[index])) for index, chunk_id in chunk_node_indexes),
            key=lambda item: item[1],
            reverse=True,
        )
        return ranked[:top_k]

    async def get_labels(self, kb_id: str | None = None) -> list[str]:
        effective_kb_id = kb_id or self.kb_id
        if not effective_kb_id:
            return []
        label = safe_neo4j_label(effective_kb_id)

        cypher = f"""
        MATCH (n:MilvusKB:`{label}`)
        UNWIND labels(n) AS node_label
        WITH DISTINCT node_label
        WHERE node_label <> 'MilvusKB' AND node_label <> $kb_id
        RETURN node_label
        ORDER BY node_label
        """
        try:
            records = await _run_neo4j_query_io(self._get_labels_sync, cypher, effective_kb_id)
            return [record["node_label"] for record in records]
        except Exception as e:
            logger.error(f"Failed to get Milvus graph labels: {e}")
            return []

    def _get_labels_sync(self, cypher: str, kb_id: str) -> list[Any]:
        return neo4j_read(self.driver, cypher, kb_id=kb_id)

    async def get_stats(self, kb_id: str | None = None) -> dict[str, Any]:
        effective_kb_id = kb_id or self.kb_id
        if not effective_kb_id:
            return {"total_nodes": 0, "total_edges": 0, "entity_types": []}
        label = safe_neo4j_label(effective_kb_id)

        stats_cypher = f"""
        MATCH (n:MilvusKB:`{label}`)
        WITH count(n) AS node_count
        OPTIONAL MATCH (:MilvusKB:`{label}`)-[r]->(:MilvusKB:`{label}`)
        RETURN node_count, count(r) AS edge_count
        """
        label_cypher = f"""
        MATCH (n:Entity:MilvusKB:`{label}`)
        WITH n.label AS entity_label, count(*) AS count
        RETURN entity_label, count
        ORDER BY count DESC
        """
        try:
            return await _run_neo4j_query_io(self._get_stats_sync, stats_cypher, label_cypher)
        except Exception as e:
            logger.error(f"Failed to get Milvus graph stats: {e}")
            return {"total_nodes": 0, "total_edges": 0, "entity_types": []}

    def _get_stats_sync(self, stats_cypher: str, label_cypher: str) -> dict[str, Any]:
        with self.driver.session() as session:
            stats = session.run(stats_cypher).single()
            label_stats = session.run(label_cypher)
            return {
                "total_nodes": stats["node_count"] if stats else 0,
                "total_edges": stats["edge_count"] if stats else 0,
                "entity_types": [{"type": row["entity_label"], "count": row["count"]} for row in label_stats],
            }

    async def _get_milvus_kb(self, kb_id: str):
        """查询并校验图谱构建所需的 Milvus 知识库。"""
        # 按业务 ID 从知识库仓储查询实体。
        kb = await self.kb_repo.get_by_kb_id(kb_id)
        # 查询不到时立即报明确的业务错误。
        if kb is None:
            raise ValueError(f"知识库 {kb_id} 不存在")
        # 独立图谱构建仅适用于 Milvus 知识库，类型比较忽略大小写。
        if (kb.kb_type or "").lower() != "milvus":
            raise ValueError("仅 Milvus 知识库支持独立图谱构建")
        # 返回通过校验的知识库实体。
        return kb

    def _get_locked_config(self, additional_params: dict[str, Any]) -> dict[str, Any]:
        """从知识库扩展参数中取出已确认的图谱构建配置。"""
        # 配置缺失时使用空字典，便于后续统一校验。
        config = additional_params.get(GRAPH_CONFIG_KEY) or {}
        # 未锁定的配置尚未被用户确认，禁止启动构建。
        if not config.get("locked"):
            raise ValueError("请先确认并锁定图谱抽取配置")
        # 抽取器类型是创建运行时抽取器的必填字段。
        if not config.get("extractor_type"):
            raise ValueError("图谱抽取配置缺少 extractor_type")
        # 返回已通过必要校验的锁定配置。
        return config

    def _public_config(self, config: dict[str, Any]) -> dict[str, Any] | None:
        if not config:
            return None
        return {
            "locked": bool(config.get("locked")),
            "extractor_type": config.get("extractor_type"),
            "extractor_options": self._runtime_extractor_options(config),
            "created_at": config.get("created_at"),
            "created_by": config.get("created_by"),
            "updated_at": config.get("updated_at"),
            "updated_by": config.get("updated_by"),
        }

    @staticmethod
    def _build_where(exclude_chunk: bool, keyword: str) -> str:
        """
            根据参数动态构建 Cypher 查询的 WHERE 子句（不含 "WHERE" 关键字时返回空字符串）。

            :param exclude_chunk: 是否排除 Chunk 类型节点；为 True 时在 WHERE 中加入 "NOT n:Chunk"。
            :param keyword: 关键字，用于对 name / content_preview / chunk_id 做不区分大小写的模糊匹配；
                        为空或等于 "*" 时不加入关键字过滤。
            :return: 拼接好的 WHERE 子句字符串；若没有任何过滤条件则返回空字符串。
        """
        clauses = []
        # 如果需要排除 Chunk 节点，追加排除条件
        if exclude_chunk:
            clauses.append("NOT n:Chunk")
        # 如果关键字有效（非空且不是通配符 "*"），追加模糊匹配条件
        if keyword and keyword != "*":
            # 对 name、content_preview、chunk_id 三个字段分别做 toLower + CONTAINS 匹配，
            # 用 coalesce 把 null 转成空字符串避免空值报错，三者之间用 OR 连接
            clauses.append(
                "(toLower(coalesce(n.name, '')) CONTAINS toLower($keyword)"
                " OR toLower(coalesce(n.content_preview, '')) CONTAINS toLower($keyword)"
                " OR toLower(coalesce(n.chunk_id, '')) CONTAINS toLower($keyword))"
            )
        return "WHERE " + " AND ".join(clauses) if clauses else ""

    def _build_query(self, label: str, keyword: str, limit: int, max_depth: int, exclude_chunk: bool = False) -> str:
        """
            根据查询参数动态构建 Cypher 查询语句（仅节点查询，或节点+子图扩展）。

            :param label: 节点标签（Neo4j label），用于限定 MATCH 的节点类型。
            :param keyword: 关键字，用于 WHERE 子句中的模糊匹配。
            :param limit: 种子节点数量上限。
            :param max_depth: 子图扩展最大深度；<=0 表示不扩展子图。
            :param exclude_chunk: 是否在查询/路径过滤中排除 Chunk 类型节点。
            :return: 拼接好的 Cypher 查询字符串。
        """

        where = self._build_where(exclude_chunk, keyword)

        # 如果不扩展子图，返回仅查询节点的简单 Cypher
        if max_depth <= 0:
            return f"""
            MATCH (n:MilvusKB:`{label}`)
            {where}
            RETURN n AS h, null AS r, null AS t
            LIMIT $limit
            """

        # 子图扩展场景：构造路径上节点的类型过滤条件
        path_node_filter = f"path_node:MilvusKB AND path_node:`{label}`"
        # 如果排除 chunk，则路径中节点也不允许是 Chunk 类型
        if exclude_chunk:
            path_node_filter += " AND NOT path_node:Chunk"

        # 返回子图扩展的 Cypher：先用 LIMIT 取种子节点，再基于种子做深度扩展，
        # 使用 path_limit 限制路径中间结果数量，最后聚合出 nodes 和 edges 两条结果流
        return f"""
        MATCH (n:MilvusKB:`{label}`)
        {where}
        WITH n LIMIT $limit
        WITH collect(n) AS seeds
        UNWIND seeds AS seed
        OPTIONAL MATCH p = (seed)-[*1..{max_depth}]-(m:MilvusKB:`{label}`)
        WHERE all(path_node IN nodes(p) WHERE {path_node_filter})
        WITH seeds, p
        LIMIT $path_limit
        WITH seeds, collect(p) AS paths
        RETURN reduce(path_nodes = [], path IN paths | path_nodes + nodes(path)) + seeds AS nodes,
               reduce(path_edges = [], path IN paths | path_edges + relationships(path)) AS edges
        """

    def _process_query_result(self, result, limit: int, kb_id: str, exclude_chunk: bool = False) -> dict[str, Any]:
        """
            处理仅节点查询（非子图）的 Cypher 结果，归一化为 nodes/edges 结构。

            :param result: Neo4j session.run 返回的结果迭代器。
            :param limit: 返回节点数量上限，达到上限后提前结束。
            :param kb_id: 知识库 ID，用于节点归一化时过滤/标记知识库归属。
            :param exclude_chunk: 是否排除 Chunk 类型节点。
            :return: 统一格式的结果字典（nodes + edges）。
        """
        nodes = []
        edges = []
        node_ids = set()
        edge_ids = set()

        for record in result:
            for key in ("h", "t"):
                raw_node = record.get(key)
                if raw_node is None:
                    continue
                node = self._normalize_node(raw_node, kb_id)
                if not node or node["id"] in node_ids:
                    continue
                if exclude_chunk and node.get("type") == "Chunk":
                    continue
                nodes.append(node)
                node_ids.add(node["id"])
            raw_edge = record.get("r")
            if raw_edge is not None:
                edge = self._normalize_edge(raw_edge)
                if edge and edge["id"] not in edge_ids:
                    edges.append(edge)
                    edge_ids.add(edge["id"])
            if len(nodes) >= limit:
                break

        return self._finalize_subgraph_result(nodes, edges, limit)

    def _process_subgraph_record(self, record: Any, limit: int, kb_id: str) -> dict[str, Any]:
        """
            处理子图扩展查询（max_depth > 0）返回的单条聚合记录，把 Cypher 用 reduce 平铺出来的
            原始节点/边列表归一化、去重、过滤悬空边，并裁剪到上限，最终返回自洽的子图结构。

            :param record: Neo4j 单条记录（result.single()），包含两个字段：
                        - "nodes": 原始节点对象列表（可能含大量重复）
                        - "edges": 原始关系对象列表（可能含大量重复）
            :param limit: 返回节点数量上限；达到上限后节点遍历提前结束。
            :param kb_id: 知识库 ID，传给 _normalize_node 用于过滤/标记节点归属。
            :return: 统一格式的结果字典 {"nodes": [...], "edges": [...]}，
                    其中所有边的两端节点都一定存在于返回的 nodes 中，且规模受 limit 约束。
        """
        nodes = []
        edges = []
        node_ids = set()
        edge_ids = set()

        for raw_node in record.get("nodes") or []:
            node = self._normalize_node(raw_node, kb_id)
            if not node or node["id"] in node_ids:
                continue
            nodes.append(node)
            node_ids.add(node["id"])
            if len(nodes) >= limit:
                break

        for raw_edge in record.get("edges") or []:
            edge = self._normalize_edge(raw_edge)
            if not edge or edge["id"] in edge_ids:
                continue
            if edge["source_id"] not in node_ids or edge["target_id"] not in node_ids:
                continue
            edges.append(edge)
            edge_ids.add(edge["id"])

        return self._finalize_subgraph_result(nodes, edges, limit)

    @staticmethod
    def _finalize_subgraph_result(
        nodes: list[dict[str, Any]], edges: list[dict[str, Any]], limit: int
    ) -> dict[str, Any]:
        """
            对子图查询结果做最终收尾处理：裁剪节点数量、过滤悬空边、裁剪边数量，
            保证返回的 nodes 与 edges 构成一个自洽的子图。

            :param nodes: 已归一化的节点列表（每项为 dict，至少包含 "id" 字段）。
            :param edges: 已归一化的边列表（每项为 dict，至少包含 "id"、"source_id"、"target_id" 字段）。
            :param limit: 节点数量上限；<=0 时会被归一化为 0，最终节点为空。
            :return: 统一格式的结果字典 {"nodes": [...], "edges": [...]}，
                    其中所有边的两端节点都一定存在于返回的 nodes 中。
        """
        # 将 limit 归一化为非负整数，避免负数导致切片异常
        limit = max(0, limit)
        # 按上限裁剪节点列表（超出部分丢弃）
        final_nodes = nodes[:limit]
        # 收集最终保留节点 id 的集合，用于后续过滤悬空边
        node_ids = {node["id"] for node in final_nodes}
        # 只保留两端节点都仍在最终节点集合中的边（避免出现指向被裁剪节点的悬空边）
        final_edges = [
            edge for edge in edges if edge.get("source_id") in node_ids and edge.get("target_id") in node_ids
        ]
        # 对边数量再做一次上限保护（最多为节点上限的 2 倍），并返回最终结果
        return {"nodes": final_nodes, "edges": final_edges[: limit * 2]}

    def _normalize_node(self, raw_node: Any, kb_id: str | None = None) -> dict[str, Any]:
        if hasattr(raw_node, "element_id"):
            node_id = raw_node.element_id
            labels = list(raw_node.labels)
            properties = dict(raw_node.items())
        elif isinstance(raw_node, dict):
            node_id = raw_node.get("id") or raw_node.get("element_id")
            labels = raw_node.get("labels", [])
            properties = raw_node.get("properties") or {k: v for k, v in raw_node.items() if k not in {"id", "labels"}}
        else:
            return {}

        effective_kb_id = kb_id or self.kb_id
        db_label = properties.get("kb_id") or effective_kb_id
        filtered_labels = [label for label in labels if label not in {"MilvusKB", db_label}]
        entity_type = "Chunk" if "Chunk" in labels else properties.get("label", "Entity")
        name = properties.get("name") or properties.get("content_preview") or properties.get("chunk_id") or "Unknown"
        return {
            "id": node_id,
            "name": name,
            "original_id": node_id,
            "type": entity_type,
            "labels": filtered_labels,
            "properties": properties,
            "normalized": {
                "name": name,
                "type": entity_type,
                "source": "milvus",
            },
            "graph_type": "milvus",
        }

    def _normalize_edge(self, raw_edge: Any) -> dict[str, Any]:
        if hasattr(raw_edge, "element_id"):
            edge_id = raw_edge.element_id
            edge_type = raw_edge.type
            source_id = raw_edge.start_node.element_id
            target_id = raw_edge.end_node.element_id
            properties = dict(raw_edge.items())
            edge_type = properties.get("type") or edge_type
        elif isinstance(raw_edge, dict):
            edge_id = raw_edge.get("id")
            edge_type = raw_edge.get("type")
            source_id = raw_edge.get("source_id")
            target_id = raw_edge.get("target_id")
            properties = raw_edge.get("properties", {})
        else:
            return {}

        return {
            "id": edge_id,
            "source_id": source_id,
            "target_id": target_id,
            "type": edge_type,
            "properties": properties,
            "normalized": {
                "type": edge_type,
                "direction": "directed",
            },
        }
