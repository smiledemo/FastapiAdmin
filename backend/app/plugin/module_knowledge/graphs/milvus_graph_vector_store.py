from __future__ import annotations

import asyncio
import os
from functools import partial
from typing import Any

from pymilvus import (
    Collection,
    connections,
    db,
    utility,
)

from app.core.logger import logger
from app.plugin.module_knowledge.graphs.graph_utils import graph_entity_collection_name, graph_triple_collection_name
from app.plugin.module_knowledge.implementations.milvus import VECTOR_METRIC_TYPE, _run_milvus_query_io
from app.plugin.module_knowledge.models.embed import build_embedding_model
from app.plugin.module_model_provider.model_provider.crud import ModelProviderMapper
from app.utils import hashstr


class MilvusGraphVectorStore:
    def __init__(self):
        self.milvus_token = os.getenv("MILVUS_TOKEN") or ""
        self.milvus_uri = os.getenv("MILVUS_URI") or "http://localhost:19530"
        self.milvus_db = os.getenv("MILVUS_DB") or "yuxi"
        self.connection_alias = f"milvus_graph_{hashstr(self.milvus_uri, 6)}"
        self._init_connection()

    def _init_connection(self) -> None:
        if not connections.has_connection(self.connection_alias):
            connections.connect(alias=self.connection_alias, uri=self.milvus_uri, token=self.milvus_token)
        try:
            if self.milvus_db not in db.list_database(using=self.connection_alias):
                db.create_database(self.milvus_db, using=self.connection_alias)
            db.using_database(self.milvus_db, using=self.connection_alias)
        except Exception as exc:
            raise RuntimeError(
                f"Failed to select Milvus graph database '{self.milvus_db}'"
            ) from exc


    async def delete_graph_records(self, kb_id: str, *, entity_ids: list[str], triple_ids: list[str]) -> None:
        tasks = []
        if entity_ids:
            tasks.append(asyncio.to_thread(self._delete_ids, graph_entity_collection_name(kb_id), entity_ids))
        if triple_ids:
            tasks.append(asyncio.to_thread(self._delete_ids, graph_triple_collection_name(kb_id), triple_ids))
        if tasks:
            await asyncio.gather(*tasks)

    async def search_entities(
        self, *, kb_id: str, query_text: str, embedding_model_spec: str, top_k: int
    ) -> list[dict[str, Any]]:
        """在指定知识库的实体向量集合中召回与查询最相似的实体。

        返回记录包含实体 ``id``、用于向量化的 ``content`` 和相似度 ``score``；
        集合尚未创建时视为没有图数据，直接返回空列表。
        """
        collection_name = graph_entity_collection_name(kb_id)
        if not await _run_milvus_query_io(utility.has_collection, collection_name, using=self.connection_alias):
            return []
        return await self._search_graph_collection(
            collection_name=collection_name,
            query_text=query_text,
            embedding_model_spec=embedding_model_spec,
            top_k=top_k,
            output_fields=["id", "content"],
        )

    async def search_triples(
        self, *, kb_id: str, query_text: str, embedding_model_spec: str, top_k: int
    ) -> list[dict[str, Any]]:
        """在指定知识库的三元组向量集合中召回与查询最相似的关系。

        除三元组 ``id``、``content`` 和 ``score`` 外，同时返回关系两端的
        ``source_id``、``target_id``，供调用方将命中关系转换为 PPR 实体种子。
        集合不存在时返回空列表。
        """
        collection_name = graph_triple_collection_name(kb_id)
        if not await _run_milvus_query_io(utility.has_collection, collection_name, using=self.connection_alias):
            return []
        return await self._search_graph_collection(
            collection_name=collection_name,
            query_text=query_text,
            embedding_model_spec=embedding_model_spec,
            top_k=top_k,
            output_fields=["id", "content", "source_id", "target_id"],
        )

    async def _search_graph_collection(
        self,
        *,
        collection_name: str,
        query_text: str,
        embedding_model_spec: str,
        top_k: int,
        output_fields: list[str],
    ) -> list[dict[str, Any]]:
        """完成实体/三元组检索共用的模型校验、查询向量生成和 Milvus 查询。"""
        if top_k <= 0:
            return []
        # 图集合的向量必须使用配置的 embedding 模型生成，其他模型类型无法参与检索。
        embedding_info = await ModelProviderMapper.get_model_info(embedding_model_spec)
        if not embedding_info or embedding_info.model_type != "embedding":
            raise ValueError(f"Unsupported embedding model: {embedding_model_spec}")
        model = build_embedding_model(embedding_info)
        embed = partial(model.abatch_encode, batch_size=int(getattr(model, "batch_size", 40) or 40))
        # abatch_encode 即使只编码一个查询也返回批量二维向量，正好符合 Milvus search 的入参格式。
        query_embedding = await embed([query_text])
        # pymilvus Collection API 为同步调用，统一交给 I/O 执行器，避免阻塞事件循环。
        return await _run_milvus_query_io(
            self._search_graph_collection_sync,
            collection_name,
            query_embedding,
            max(top_k, 1),
            output_fields,
        )

    def _search_graph_collection_sync(
        self, collection_name: str, query_embedding: list, top_k: int, output_fields: list[str]
    ) -> list[dict[str, Any]]:
        """执行同步 Milvus ANN 查询，并将命中对象整理为普通字典。"""
        collection = Collection(name=collection_name, using=self.connection_alias)
        collection.load()
        results = collection.search(
            data=query_embedding,
            anns_field="embedding",
            param={"metric_type": VECTOR_METRIC_TYPE, "params": {"nprobe": 10}},
            limit=top_k,
            output_fields=output_fields,
        )
        if not results or not results[0]:
            return []
        records = []
        for hit in results[0]:
            record = {field: hit.entity.get(field) for field in output_fields}
            # 当前图集合沿用 VECTOR_METRIC_TYPE；distance 在该度量下作为相似度分数向上传递。
            record["score"] = float(hit.distance or 0.0)
            records.append(record)
        return records


    def _delete_ids(self, collection_name: str, ids: list[str]) -> None:
        if not utility.has_collection(collection_name, using=self.connection_alias):
            return
        collection = Collection(name=collection_name, using=self.connection_alias)
        for start in range(0, len(ids), 1000):
            batch = ids[start : start + 1000]
            quoted_ids = ", ".join(f'"{item}"' for item in batch)
            collection.delete(expr=f"id in [{quoted_ids}]")

    def drop_graph_collections(self, kb_id: str) -> None:
        for collection_name in [graph_entity_collection_name(kb_id), graph_triple_collection_name(kb_id)]:
            try:
                if utility.has_collection(collection_name, using=self.connection_alias):
                    utility.drop_collection(collection_name, using=self.connection_alias)
                    logger.info(f"Dropped Milvus graph collection {collection_name}")
            except Exception as exc:
                logger.error(f"Failed to drop Milvus graph collection {collection_name}: {exc}")
                raise
