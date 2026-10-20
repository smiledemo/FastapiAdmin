from __future__ import annotations

import asyncio
import os
from functools import partial
from typing import Any

from pymilvus import (
    Collection,
    CollectionSchema,
    DataType,
    FieldSchema,
    Function,
    FunctionType,
    connections,
    db,
    utility,
)

from app.core.logger import logger
from app.plugin.module_knowledge.graphs.graph_utils import graph_entity_collection_name, graph_triple_collection_name
from app.plugin.module_knowledge.implementations.milvus import CONTENT_ANALYZER_PARAMS, CONTENT_SPARSE_FIELD, VECTOR_METRIC_TYPE, _run_milvus_query_io
from app.plugin.module_knowledge.models.embed import select_embedding_model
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

    async def upsert_graph_records(
            self,
            *,
            kb_id: str,
            embedding_model_spec: str,
            record_type: str,
            records: list[dict[str, Any]],
        ) -> None:
            if not records:
                return
            embedding_info = await ModelProviderMapper.get_model_info(embedding_model_spec)
            if not embedding_info or embedding_info.model_type != "embedding":
                raise ValueError(f"Unsupported embedding model: {embedding_model_spec}")

            if record_type == "entity":
                collection = await asyncio.to_thread(self._get_or_create_entity_collection, kb_id, embedding_info)
            elif record_type == "triple":
                collection = await asyncio.to_thread(self._get_or_create_triple_collection, kb_id, embedding_info)
            else:
                raise ValueError(f"Unsupported graph vector record type: {record_type}")

            embed = await self._get_embedding_function(embedding_model_spec)
            embeddings = await embed([record["content"] for record in records])
            if record_type == "entity":
                await asyncio.to_thread(self._upsert_entities, collection, records, embeddings)
            else:
                await asyncio.to_thread(self._upsert_triples, collection, records, embeddings)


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
        embed = await self._get_embedding_function(embedding_model_spec)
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
        """删除指定知识库对应的 Milvus 图集合。

            根据知识库 ID 推导出实体集合与三元组集合的名称，
            依次尝试删除这两个集合。集合不存在时跳过，删除失败时记录日志并抛出异常。

            Args:
                kb_id: 知识库 ID。

            Returns:
                None。

            Raises:
                Exception: 删除任一集合失败时重新抛出原始异常。
        """
        for collection_name in [graph_entity_collection_name(kb_id), graph_triple_collection_name(kb_id)]:
            try:
                if utility.has_collection(collection_name, using=self.connection_alias):
                    utility.drop_collection(collection_name, using=self.connection_alias)
                    logger.info(f"Dropped Milvus graph collection {collection_name}")
            except Exception as exc:
                logger.error(f"Failed to drop Milvus graph collection {collection_name}: {exc}")
                raise

    async def _get_embedding_function(self, embedding_model_spec: str):
        model = await select_embedding_model(embedding_model_spec)
        batch_size = int(getattr(model, "batch_size", 40) or 40)
        return partial(model.abatch_encode, batch_size=batch_size)

    def _get_or_create_entity_collection(self, kb_id: str, embedding_info: Any) -> Collection:
        collection_name = graph_entity_collection_name(kb_id)
        fields = [
            FieldSchema(name="id", dtype=DataType.VARCHAR, max_length=100, is_primary=True),
            FieldSchema(
                name="content",
                dtype=DataType.VARCHAR,
                max_length=65535,
                enable_analyzer=True,
                analyzer_params=CONTENT_ANALYZER_PARAMS,
            ),
            FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=embedding_info.dimension or 1024),
            FieldSchema(name=CONTENT_SPARSE_FIELD, dtype=DataType.SPARSE_FLOAT_VECTOR),
        ]
        return self._get_or_create_collection(collection_name, fields, embedding_info)

    def _get_or_create_triple_collection(self, kb_id: str, embedding_info: Any) -> Collection:
        collection_name = graph_triple_collection_name(kb_id)
        fields = [
            FieldSchema(name="id", dtype=DataType.VARCHAR, max_length=100, is_primary=True),
            FieldSchema(
                name="content",
                dtype=DataType.VARCHAR,
                max_length=65535,
                enable_analyzer=True,
                analyzer_params=CONTENT_ANALYZER_PARAMS,
            ),
            FieldSchema(name="source_id", dtype=DataType.VARCHAR, max_length=100),
            FieldSchema(name="target_id", dtype=DataType.VARCHAR, max_length=100),
            FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=embedding_info.dimension or 1024),
            FieldSchema(name=CONTENT_SPARSE_FIELD, dtype=DataType.SPARSE_FLOAT_VECTOR),
        ]
        return self._get_or_create_collection(collection_name, fields, embedding_info)

    def _get_or_create_collection(
        self, collection_name: str, fields: list[FieldSchema], embedding_info: Any
    ) -> Collection:
        if utility.has_collection(collection_name, using=self.connection_alias):
            return Collection(name=collection_name, using=self.connection_alias)

        bm25_function = Function(
            name="content_bm25",
            input_field_names=["content"],
            output_field_names=[CONTENT_SPARSE_FIELD],
            function_type=FunctionType.BM25,
        )
        schema = CollectionSchema(
            fields=fields,
            description=f"Knowledge graph collection {collection_name} using {embedding_info.model_id}",
            functions=[bm25_function],
        )
        collection = Collection(name=collection_name, schema=schema, using=self.connection_alias)
        collection.create_index(
            "embedding", {"metric_type": VECTOR_METRIC_TYPE, "index_type": "IVF_FLAT", "params": {"nlist": 1024}}
        )
        collection.create_index(
            CONTENT_SPARSE_FIELD,
            {
                "metric_type": "BM25",
                "index_type": "SPARSE_INVERTED_INDEX",
                "params": {"inverted_index_algo": "DAAT_MAXSCORE"},
            },
        )
        return collection

    def _upsert_entities(self, collection: Collection, records: list[dict[str, Any]], embeddings: list) -> None:
        collection.upsert(
            [
                [record["id"] for record in records],
                [record["content"] for record in records],
                embeddings,
            ]
        )

    def _upsert_triples(self, collection: Collection, records: list[dict[str, Any]], embeddings: list) -> None:
        collection.upsert(
            [
                [record["id"] for record in records],
                [record["content"] for record in records],
                [record["source_id"] for record in records],
                [record["target_id"] for record in records],
                embeddings,
            ]
        )
