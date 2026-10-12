
import asyncio
import os
import re
import threading
import traceback
from dataclasses import MISSING, dataclass, field, fields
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

from app.ai_services.config.options import system_options
from app.core.logger import logger
from app.plugin.module_knowledge.base import FileStatus, KnowledgeBase
from app.plugin.module_knowledge.chunking.ragflow_like.dispatcher import chunk_markdown
from app.plugin.module_knowledge.chunking.ragflow_like.nlp import count_tokens
from app.plugin.module_knowledge.graphs.milvus_graph_service import MilvusGraphService
from app.plugin.module_knowledge.knowledge_chunk.crud import KnowledgeChunkMapper
from app.plugin.module_knowledge.knowledge_file.crud import KnowledgeFilesMapper
from app.plugin.module_knowledge.models.embed import build_embedding_model
from app.plugin.module_knowledge.utils.kb_utils import resolve_processing_params
from app.plugin.module_model_provider.model_provider.crud import ModelProviderMapper
from app.utils import hashstr

# 稀疏向量字段的名字，固定为 "content_sparse"
# Milvus 2.5+ 支持稀疏向量，用于全文/关键词检索，和稠密向量形成混合搜索
# 这里把字段名抽成常量，避免各处硬编码写错
CONTENT_SPARSE_FIELD = "content_sparse"

# 稀疏向量字段的中文分词分析器配置
# type="chinese" 表示用 Milvus 内置的中文分词器处理文本
# 建集合时把这个参数传给稀疏向量字段，Milvus 才能正确切词并生成稀疏向量
CONTENT_ANALYZER_PARAMS = {"type": "chinese"}

# 向量相似度的度量方式，统一用余弦相似度
# 所有集合建索引和搜索时都必须用这个值，保证分数可比、可合并排序
VECTOR_METRIC_TYPE = "COSINE"

# 批量 embedding 的批大小
# 往 Milvus 插入数据前，需要先把文本转成向量
# 一次处理 200 个 chunk，避免单次请求过大导致超时或内存飙升
MILVUS_CHUNK_EMBED_BATCH_SIZE = 200

@dataclass(kw_only=True) # 装饰器：将类转换为数据类，且自动生成常见方法，且只允许关键字参数
class MilvusRetrievalConfig:
    search_mode: str = field(
        default="vector",
        metadata={
            "label": "检索模式",
            "type": "select",
            "options": [
                {"value": "vector", "label": "向量检索", "description": "仅使用向量相似度检索"}
            ],
            "description": "选择检索模式",
        }
    )
    final_top_k: int = field(
        default=10,
        metadata={
            "label": "最终返回 Chunk 数",
            "type": "number",
            "min": 1,
            "max": 100,
            "description": "重排序后返回给前端的文档数量",
        },
    )
    similarity_threshold: float = field(
        default=0.0,
        metadata={
            "label": "相似度阈值（0-1）",
            "type": "number",
            "min": 0.0,
            "max": 1.0,
            "step": 0.1,
            "description": "过滤相似度低于此值的结果",
        },
    )
    bm25_top_k: int = field(
        default=50,
        metadata={
            "label": "BM25 召回数量",
            "type": "number",
            "min": 1,
            "max": 200,
            "description": "BM25 全文检索和混合检索中的 BM25 候选数量",
        },
    )
    vector_weight: float = field(
        default=0.7,
        metadata={
            "label": "向量检索权重",
            "type": "number",
            "min": 0.0,
            "max": 1.0,
            "step": 0.1,
            "description": "混合检索中向量召回结果的融合权重",
        },
    )
    bm25_weight: float = field(
        default=0.3,
        metadata={
            "label": "BM25 权重",
            "type": "number",
            "min": 0.0,
            "max": 1.0,
            "step": 0.1,
            "description": "混合检索中 BM25 召回结果的融合权重",
        },
    )
    bm25_drop_ratio_search: float = field(
        default=0.0,
        metadata={
            "label": "BM25 稀疏项丢弃比例",
            "type": "number",
            "min": 0.0,
            "max": 1.0,
            "step": 0.1,
            "description": "BM25 检索时丢弃低分稀疏项的比例，数值越大检索越快但可能降低召回",
        },
    )
    include_distances: bool = field(
        default=True,
        metadata={"label": "显示相似度", "type": "boolean", "description": "在结果中显示相似度分数"},
    )
    use_graph_retrieval: bool = field(
        default=False,
        metadata={"label": "启用图检索", "type": "boolean", "description": "是否启用实体和三元组扩散检索"},
    )
    graph_entity_top_k: int = field(
        default=10,
        metadata={
            "label": "图实体召回数量",
            "type": "number",
            "min": 1,
            "max": 100,
            "depend_on": ("use_graph_retrieval", True),
            "description": "通过 Query 召回的实体数量",
        },
    )
    graph_triple_top_k: int = field(
        default=10,
        metadata={
            "label": "图三元组召回数量",
            "type": "number",
            "min": 1,
            "max": 100,
            "depend_on": ("use_graph_retrieval", True),
            "description": "通过 Query 召回的三元组数量",
        },
    )
    graph_max_nodes: int = field(
        default=10000,
        metadata={
            "label": "图检索最大节点数",
            "type": "number",
            "min": 100,
            "max": 50000,
            "depend_on": ("use_graph_retrieval", True),
            "description": "2-hop 扩散子图最多读取的节点数量",
        },
    )
    graph_top_k: int = field(
        default=20,
        metadata={
            "label": "图召回 Chunk 数",
            "type": "number",
            "min": 1,
            "max": 200,
            "depend_on": ("use_graph_retrieval", True),
            "description": "PPR 后从图谱路径召回的 Chunk 数量",
        },
    )
    graph_weight: float = field(
        default=1.0,
        metadata={
            "label": "图检索融合权重",
            "type": "number",
            "min": 0.0,
            "max": 5.0,
            "step": 0.1,
            "depend_on": ("use_graph_retrieval", True),
            "description": "排名融合时图检索结果的权重",
        },
    )
    ppr_damping: float = field(
        default=0.85,
        metadata={
            "label": "PPR 阻尼系数",
            "type": "number",
            "min": 0.1,
            "max": 0.99,
            "step": 0.01,
            "depend_on": ("use_graph_retrieval", True),
            "description": "Personalized PageRank 的阻尼系数",
        },
    )
    use_reranker: bool = field(
        default=False,
        metadata={"label": "启用重排序", "type": "boolean", "description": "是否使用精排模型对检索结果进行重排序"},
    )
    reranker_model: str = field(
        default="",
        metadata={
            "label": "重排序模型",
            "type": "select",
            "depend_on": ("use_reranker", True),
            "description": "选择用于本次查询的重排序模型",
            "options_provider": "rerank_models",
        },
    )
    recall_top_k: int = field(
        default=50,
        metadata={
            "label": "召回数量",
            "type": "number",
            "min": 10,
            "max": 200,
            "depend_on": ("use_reranker", True),
            "description": "向量检索或混合检索保留的候选数量（启用重排序时有效）",
        },
    )

def _retrieval_config_options(rerank_models: list[dict] | None = None) -> list[dict[str, Any]]:
    """检索默认参数设置"""
    options = []
    for config_field in fields(MilvusRetrievalConfig):
        metadata = dict(config_field.metadata)
        options_provider = metadata.pop("options_provider", None)
        default = None if config_field.default is MISSING else config_field.default
        option = {
            "key": config_field.name,
            "default": default,
            **metadata,
        }
        if options_provider == "rerank_models":
            # 查询重排模型
            option["options"] = [
                {
                    "value": f"{info.model_provider_id}:{info.model_id}",
                    "label": info.display_name or info.model_id,
                    "description": f"重排序模型 - {info.model_type}"
                }
                for info in (rerank_models or [])]
        options.append(option)
    return options


class MilvusKB(KnowledgeBase):
    """基于 Milvus 的生产级向量库"""

    kb_type = "milvus"
    name = "Milvus"
    description = "基于 Milvus 的生产级向量知识库，适合高性能部署"

    def __init__(self, work_dir: str, **kwargs):
        """
        初始化 Milvus 知识库

        Args:
            work_dir: 工作目录
            **kwargs: 其他配置参数
        """
        super().__init__(work_dir)

        # Milvus 配置
        # self.milvus_host = kwargs.get('milvus_host', os.getenv('MILVUS_HOST', 'localhost'))
        # self.milvus_port = kwargs.get('milvus_port', int(os.getenv('MILVUS_PORT', '19530')))
        self.milvus_token = kwargs.get("milvus_token", os.getenv("MILVUS_TOKEN") or "")
        self.milvus_uri = kwargs.get("milvus_uri", os.getenv("MILVUS_URI") or "http://localhost:19530")
        self.milvus_db = kwargs.get("milvus_db") or os.getenv("MILVUS_DB") or "yuxi"

        # 连接名称
        connection_key = f"{self.milvus_uri}|{self.milvus_db}|{work_dir}"
        self.connection_alias = f"milvus_{hashstr(connection_key, 12)}"

        # 存储集合映射 {kb_id: Collection}
        self.collections: dict[str, Any] = {}
        # 同一实例内按知识库加异步锁，避免并发首次索引时重复创建同名 collection。
        self._collection_locks: dict[str, asyncio.Lock] = {}
        # Milvus ORM 连接是同步初始化的，线程锁用于保护并发 to_thread 场景。
        self._connection_lock = threading.Lock()
        # 连接采用懒加载；解析文件等不访问向量库的操作无需依赖 Milvus 在线。
        self._connection_initialized = False

        logger.info("MilvusKB initialized")

    def _init_connection(self):
        """初始化 Milvus 连接"""
        try:
            # 连接到 Milvus
            if not connections.has_connection(self.connection_alias):
                connections.connect(alias=self.connection_alias, uri=self.milvus_uri, token=self.milvus_token)

            # 创建数据库（如果不存在）
            try:
                if self.milvus_db not in db.list_database(using=self.connection_alias):
                    db.create_database(self.milvus_db, using=self.connection_alias)
                db.using_database(self.milvus_db, using=self.connection_alias)
            except Exception as e:
                raise RuntimeError(
                    f"Failed to select Milvus database '{self.milvus_db}' "
                    f"with alias '{self.connection_alias}'"
                ) from e

            logger.info(f"Connected to Milvus at {self.milvus_uri}")
            self._connection_initialized = True

        except Exception as e:
            logger.error(f"Failed to connect to Milvus: {e}")
            raise

    def _ensure_connection(self) -> None:
        """按需初始化 Milvus 连接，并保证同一实例只初始化一次。

        文件解析和元数据更新不访问向量库，所以构造 ``MilvusKB`` 时不立即
        连接 Milvus。只有创建、读取或删除 collection 前才调用本方法。
        双重检查配合线程锁，避免多个 ``to_thread`` 任务同时重复建连。
        """
        if self._connection_initialized:
            return
        with self._connection_lock:
            if not self._connection_initialized:
                self._init_connection()

    async def _create_kb_instance(self, kb_id: str, embedding_model_spec: str | None) -> Any:
        """在线程中创建或加载 Milvus 集合，避免阻塞 worker heartbeat。"""
        if not embedding_model_spec:
            raise ValueError(f"Embedding model spec not found for database {kb_id}")
        embedding_info = await ModelProviderMapper.get_model_info(embedding_model_spec)
        if not embedding_info or embedding_info.model_type != "embedding":
            raise ValueError(f"Unsupported embedding model: {embedding_model_spec}")
        return await asyncio.to_thread(self._create_kb_instance_sync, kb_id, embedding_info)

    def _create_kb_instance_sync(self, kb_id: str, embedding_info: Any) -> Any:
        """同步创建或加载 Milvus 集合。"""
        self._ensure_connection()
        logger.info(f"Creating Milvus collection for {kb_id}")

        collection_name = kb_id

        try:
            # 检查集合是否存在
            if utility.has_collection(collection_name, using=self.connection_alias):
                collection = Collection(name=collection_name, using=self.connection_alias)

                # provider_id 不影响 collection 兼容性，但 model_id 和向量维度
                # 都必须一致，避免同维度的不同模型混写到同一个向量空间。
                if not self._collection_embedding_matches(collection, embedding_info):
                    raise RuntimeError(
                        f"Collection {collection_name} is incompatible with embedding model "
                        f"'{embedding_info.model_id}' (dim={self._embedding_dimension(embedding_info)}); "
                        "run an explicit collection migration before indexing"
                    )

                if not self._collection_supports_bm25(collection):
                    raise RuntimeError(
                        f"Collection {collection_name} does not support the required BM25 schema; "
                        "run an explicit collection migration before indexing"
                    )

                logger.info(f"Retrieved existing collection: {collection_name}")
                return collection
            else:
                logger.info(f"Collection {collection_name} not found, creating new one")
                return self._create_new_collection(collection_name, embedding_info, kb_id)

        except (connections.MilvusException, RuntimeError) as e:
            logger.error(f"Error checking collection {collection_name}: {e}")
            raise
        except Exception as e:
            logger.error(f"Unexpected error while managing collection {collection_name}: {e}")
            logger.debug(f"Traceback: {traceback.format_exc()}")
            raise

    def _create_new_collection(self, collection_name: str, embedding_info: Any, kb_id: str) -> Collection:
        """创建新的 Milvus 集合"""
        embedding_dim = self._embedding_dimension(embedding_info)
        model_name = embedding_info.model_id

        # 定义集合Schema
        fields = [
            # 主键：字符串类型，最大长度 100
            # 用 VARCHAR 而不是自增 INT64，是因为业务上想自己控制 ID（比如用 UUID 或拼接的规则）
            FieldSchema(name="id", dtype=DataType.VARCHAR, max_length=100, is_primary=True),

            # 文本内容字段：存 chunk 的原始文本
            # max_length=65535 是 VARCHAR 的上限，足够放一个文档片段
            # enable_analyzer=True：开启分词，Milvus 会按分析器规则把文本切词
            # analyzer_params=CONTENT_ANALYZER_PARAMS：用前面定义的 {"type": "chinese"} 中文分词
            # 这个字段配合下面的稀疏向量字段，用来做全文/关键词检索
            FieldSchema(
                name="content",
                dtype=DataType.VARCHAR,
                max_length=65535,
                enable_analyzer=True,
                analyzer_params=CONTENT_ANALYZER_PARAMS,
            ),

            # chunk 的唯一标识：一个文档被切成多个 chunk，每个 chunk 有自己的 ID
            FieldSchema(name="chunk_id", dtype=DataType.VARCHAR, max_length=100),

            # 所属文件的 ID：用来追溯这个 chunk 来自哪个原始文件
            # 删除文件时，可以按 file_id 批量删掉它所有的 chunk
            FieldSchema(name="file_id", dtype=DataType.VARCHAR, max_length=100),

            # chunk 在文件中的顺序下标：从 0 开始递增
            # 用途一：展示时按顺序还原上下文
            # 用途二：检索时可以用相邻 chunk 做扩展（取前后各一个，补全语义）
            FieldSchema(name="chunk_index", dtype=DataType.INT64),

            # 稠密向量字段：由 embedding 模型生成，用于语义检索
            # dim=embedding_dim 是变量，说明这个 Schema 的维度是动态传入的
            # 不同 embedding 模型输出维度不同（如 768、1024、1536），所以不能写死
            FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=embedding_dim),

            # 稀疏向量字段：存关键词权重，用于全文检索
            # 名字就是前面定义的常量 "content_sparse"
            # 和 content 字段配合：content 负责分词，content_sparse 负责存分词后的稀疏向量
            FieldSchema(name=CONTENT_SPARSE_FIELD, dtype=DataType.SPARSE_FLOAT_VECTOR),
        ]

         # 定义 Milvus 的 BM25 函数：
        # 从 content 字段读取文本，并将计算结果写入稀疏向量字段。
        bm25_function = Function(
            name="content_bm25",
            input_field_names=["content"],
            output_field_names=[CONTENT_SPARSE_FIELD],
            function_type=FunctionType.BM25,
        )

        # 创建 CollectionSchema，绑定字段和 BM25 函数
        schema = CollectionSchema(
            fields=fields,
            description=(
                f"Knowledge base collection for {kb_id}; "
                f"embedding_model={model_name}; embedding_dim={embedding_dim}; schema=v1"
            ),
            functions=[bm25_function],
        )

        # 创建集合
        collection = Collection(name=collection_name, schema=schema, using=self.connection_alias)

        # 创建索引：稠密向量使用 IVF_FLAT（倒排+聚类，速度快，召回略降，中等规模、通用）
        index_params = {"metric_type": VECTOR_METRIC_TYPE, "index_type": "IVF_FLAT", "params": {"nlist": 1024}}
        collection.create_index("embedding", index_params)
        # 创建索引：稀疏向量使用 BM25 倒排索引
        sparse_index_params = {
            "metric_type": "BM25",
            "index_type": "SPARSE_INVERTED_INDEX",
            "params": {"inverted_index_algo": "DAAT_MAXSCORE"},
        }
        collection.create_index(CONTENT_SPARSE_FIELD, sparse_index_params)

        logger.info(f"Created new Milvus collection: {collection_name} '{model_name=}', {embedding_dim=}")

        return collection

    @staticmethod
    def _embedding_dimension(embedding_info: Any) -> int:
        """返回创建或校验 collection 时使用的 embedding 向量维度。

        模型配置未填写维度时与 collection 创建逻辑保持一致，暂时回退到
        1024。该方法不比较供应商和模型 ID，因为 Milvus 字段兼容性的硬性
        条件是实际写入向量的维度与 schema 一致。
        """
        return int(getattr(embedding_info, "dimension", 0) or 1024)

    @staticmethod
    def _collection_embedding_model_id(collection: Collection) -> str | None:
        """从新旧 description 格式中读取 embedding model_id。

        支持当前的 ``embedding_model=...`` 格式、曾使用过的
        ``embedding=provider:model`` 格式，以及最早的 ``using model`` 格式。
        provider_id 只用于定位旧格式中的分隔位置，不参与兼容性比较。
        """
        description = collection.description or ""

        current = re.search(r"(?:^|; )embedding_model=(.*?);", description)
        if current:
            return current.group(1)

        previous = re.search(r"(?:^|; )embedding=[^:;]*:(.*?); dim=", description)
        if previous:
            return previous.group(1)

        legacy_prefix = f"Knowledge base collection for {collection.name} using "
        if description.startswith(legacy_prefix):
            return description[len(legacy_prefix):]
        return None

    def _collection_embedding_matches(self, collection: Collection, embedding_info: Any) -> bool:
        """检查 collection 的 model_id、向量字段类型和维度是否兼容。

        直接读取 schema 中的 ``embedding`` 字段类型和维度，并从新旧
        description 格式中读取 model_id。provider_id 不参与比较；
        返回 ``False`` 时调用方只报告迁移要求，不会自动删除现有数据。
        """
        embedding_field = next(
            (field for field in collection.schema.fields if field.name == "embedding"),
            None,
        )
        if embedding_field is None or embedding_field.dtype != DataType.FLOAT_VECTOR:
            return False
        actual_dim = int((embedding_field.params or {}).get("dim", 0))
        expected_dim = self._embedding_dimension(embedding_info)
        actual_model_id = self._collection_embedding_model_id(collection)
        return actual_model_id == str(embedding_info.model_id) and actual_dim == expected_dim

    def _collection_supports_bm25(self, collection: Collection) -> bool:
        """检查集合是否具备 Milvus 内置 BM25 所需的 schema。"""
        fields = {field.name: field for field in collection.schema.fields}
        content_field = fields.get("content")
        sparse_field = fields.get(CONTENT_SPARSE_FIELD)
        if not content_field or content_field.dtype != DataType.VARCHAR:
            return False
        if content_field.params.get("enable_analyzer") is not True:
            return False
        if not sparse_field or sparse_field.dtype != DataType.SPARSE_FLOAT_VECTOR:
            return False

        for function in collection.schema.functions:
            if (
                function.type == FunctionType.BM25
                and function.input_field_names == ["content"]
                and function.output_field_names == [CONTENT_SPARSE_FIELD]
            ):
                return True
        return False

    @classmethod
    def get_query_params_config(cls, kb_id: str, **kwargs) -> dict:
        """获取 Milvus 知识库的查询参数配置"""
        return {"type": "milvus", "options": _retrieval_config_options(rerank_models= kwargs.get("rerank_models"))}
    
    @classmethod
    def get_default_query_params(cls, kb_id: str, **kwargs) -> dict[str, Any]:
        """从查询参数配置中提取默认值。"""
        config = cls.get_query_params_config(kb_id, **kwargs)
        defaults = {
            option["key"]: option["default"]
            for option in config.get("options", [])
            if "default" in option
        }
        return {"options": defaults}

    async def _initialize_kb_instance(self, instance: Any) -> None:
        """初始化 Milvus 集合（加载到内存）"""
        try:
            await asyncio.to_thread(instance.load)
            logger.info("Milvus collection loaded into memory")
        except Exception as e:
            raise RuntimeError("Failed to load Milvus collection into memory") from e

    @staticmethod
    def _get_embedding_function(embedding_model: Any, *, sync: bool = False):
        """获取 embedding 编码函数。sync=True 返回同步版本，否则返回异步版本。"""

        batch_size = int(getattr(embedding_model, "batch_size", 40) or 40)
        method = embedding_model.batch_encode if sync else embedding_model.abatch_encode
        return partial(method, batch_size=batch_size)

    async def _get_or_create_milvus_collection(self, kb_id: str, embedding_model_spec: str | None):
        """获取或创建 Milvus 集合"""
        if kb_id in self.collections:
            return self.collections[kb_id]

        lock = self._collection_locks.setdefault(kb_id, asyncio.Lock())
        async with lock:
            if kb_id in self.collections:
                return self.collections[kb_id]
            try:
                collection = await self._create_kb_instance(kb_id, embedding_model_spec)
                await self._initialize_kb_instance(collection)

                self.collections[kb_id] = collection
                return collection

            except Exception as e:
                logger.error(f"Failed to create Milvus collection for {kb_id}: {e}")
                logger.error(f"Traceback: {traceback.format_exc()}")
                raise

    def _split_text_into_chunks(
        self, text: str, file_id: str, filename: str, params: dict, embed_fn=None
    ) -> list[dict]:
        """将文本分割成块"""
        return chunk_markdown(text, file_id, filename, params, embed_fn=embed_fn)

    def _calculate_chunk_stats(self, chunks: list[dict]) -> dict[str, int]:
        return {
            "chunk_count": len(chunks),
            "token_count": sum(count_tokens(chunk["content"]) for chunk in chunks),
        }

    def _build_chunk_pg_records(self, kb_id: str, chunks: list[dict]) -> list[dict[str, Any]]:
        return [
            {
                "chunk_id": chunk["chunk_id"],
                "file_id": chunk["file_id"],
                "kb_id": kb_id,
                "chunk_index": chunk["chunk_index"],
                "content": chunk["content"],
                "start_char_pos": chunk.get("start_char_pos"),
                "end_char_pos": chunk.get("end_char_pos"),
                "start_token_pos": chunk.get("start_token_pos"),
                "end_token_pos": chunk.get("end_token_pos"),
                "graph_indexed": bool(chunk.get("graph_indexed", False)),
                "ent_ids": chunk.get("ent_ids"),
                "tags": chunk.get("tags"),
                "extraction_result": chunk.get("extraction_result"),
            }
            for chunk in chunks
        ]

    async def _insert_chunks_to_stores(
        self,
        kb_id: str,
        file_id: str,
        collection: Collection,
        chunks: list[dict],
        embeddings: list,
    ) -> None:
        if not chunks:
            return

        entities = [
            [chunk["id"] for chunk in chunks],
            [chunk["content"] for chunk in chunks],
            [chunk["chunk_id"] for chunk in chunks],
            [chunk["file_id"] for chunk in chunks],
            [chunk["chunk_index"] for chunk in chunks],
            embeddings,
        ]
        chunk_repo = KnowledgeChunkMapper()

        def _insert_milvus_records():
            collection.insert(entities)

        pg_task = chunk_repo.batch_upsert(self._build_chunk_pg_records(kb_id, chunks))
        milvus_task = asyncio.to_thread(_insert_milvus_records)
        results = await asyncio.gather(pg_task, milvus_task, return_exceptions=True)
        errors = [result for result in results if isinstance(result, Exception)]
        if not errors:
            return

        logger.error(f"Chunk double-write failed for file {file_id}, rolling back PostgreSQL and Milvus chunks")
        try:
            await chunk_repo.delete_by_file_id(file_id)
        except Exception as cleanup_error:
            logger.error(f"Failed to rollback PostgreSQL chunks for {file_id}: {cleanup_error}")
        try:
            await self._delete_file_chunks_from_milvus(collection, file_id)
        except Exception as cleanup_error:
            logger.error(f"Failed to rollback Milvus chunks for {file_id}: {cleanup_error}")
        raise errors[0]

    async def _embed_and_store_chunks(
        self,
        kb_id: str,
        file_id: str,
        collection: Collection,
        chunks: list[dict],
        embedding_function,
        *,
        chunk_batch_size: int = MILVUS_CHUNK_EMBED_BATCH_SIZE,
    ) -> None:
        """对 chunks 进行分批嵌入并存储到 Milvus 和 PostgreSQL"""
        if not chunks:
            return

        chunk_batch_size = max(int(chunk_batch_size), 1)
        for start in range(0, len(chunks), chunk_batch_size):
            batch_chunks = chunks[start : start + chunk_batch_size]
            texts = [chunk["content"] for chunk in batch_chunks]
            embeddings = await embedding_function(texts)
            await self._insert_chunks_to_stores(
                kb_id,
                file_id,
                collection,
                batch_chunks,
                embeddings,
            )

    async def _get_existing_milvus_collection(self, kb_id: str) -> Collection | None:
        """获取已存在的集合，不因删除操作创建新集合。"""
        collection = self.collections.get(kb_id)
        if collection is not None:
            return collection

        def load_existing_collection() -> Collection | None:
            self._ensure_connection()
            if not utility.has_collection(kb_id, using=self.connection_alias):
                return None
            return Collection(name=kb_id, using=self.connection_alias)

        return await asyncio.to_thread(load_existing_collection)

    async def _delete_file_chunks_from_milvus(self, collection: Collection, file_id: str) -> None:
        escaped_file_id = str(file_id).replace("\\", "\\\\").replace('"', '\\"')
        expr = f'file_id == "{escaped_file_id}"'

        def delete_from_milvus() -> bool:
            results = collection.query(expr=expr, output_fields=["id"], limit=1)
            if not results:
                return False
            collection.delete(expr)
            return True

        if await asyncio.to_thread(delete_from_milvus):
            logger.info(f"Deleted chunks for file {file_id} from Milvus")
        else:
            logger.info(f"File {file_id} not found in Milvus, skipping delete operation")

    async def index_file(
        self,
        kb_id: str,
        file_id: str,
        operator_id: str | None = None,
        params: dict | None = None,
        *,
        embedding_model_spec: str | None,
        additional_params: dict[str, Any],
        processing_task_id: str | None = None,
        processing_owner: str | None = None,
    ) -> dict:
        """
        Index parsed file (Status: INDEXING -> INDEXED/ERROR_INDEXING)

        Args:
            kb_id: Database ID
            file_id: File ID
            operator_id: ID of the user performing the operation
            params: Override processing params to apply during indexing (merged on top of stored params)

        Returns:
            Updated file metadata
        """
        # Get/Create collection
        collection = await self._get_or_create_milvus_collection(kb_id, embedding_model_spec)
        if not collection:
            raise ValueError(f"Failed to get Milvus collection for {kb_id}")

        embedding_info = await ModelProviderMapper.get_model_info(embedding_model_spec)
        if not embedding_info or embedding_info.model_type != "embedding":
            raise ValueError(f"Unsupported embedding model: {embedding_model_spec}")
        embedding_model = build_embedding_model(embedding_info)
        embedding_function = self._get_embedding_function(embedding_model)

        # 文件元数据
        file_meta = await self._load_file_meta(kb_id, file_id)
        allowed_statuses = {
            FileStatus.PARSED,
            FileStatus.ERROR_INDEXING,
            FileStatus.INDEXED,
            "done",
        }
        params = resolve_processing_params(
            kb_additional_params=additional_params,
            file_processing_params=file_meta.get("processing_params"),
            request_params=params,
        )
        owner_filter = (
            {"processing_task_id": processing_task_id, "processing_owner": processing_owner}
            if processing_task_id is not None and processing_owner is not None
            else {}
        )

        claim_data = {
            "status": FileStatus.INDEXING,
            "processing_params": params,
            "error_message": None,
            "processing_task_id": processing_task_id,
            "processing_owner": processing_owner,
        }
        if operator_id:
            claim_data["updated_by"] = operator_id

        claimed_record = await KnowledgeFilesMapper().update_fields_if_status(
            kb_id=kb_id,
            file_id=file_id,
            allowed_statuses=allowed_statuses,
            data=claim_data,
        )
        if claimed_record is None:
            current_meta = await self._load_file_meta(kb_id, file_id)
            current_status = current_meta.get("status")
            raise ValueError(
                f"Cannot index file with status '{current_status}'. "
                f"File must be parsed first (status should be one of: {', '.join(allowed_statuses)})"
            )

        file_meta = self._file_record_to_meta(claimed_record)
        if not file_meta.get("markdown_file"):
            reset_data = {
                "status": FileStatus.UPLOADED,
                "error_message": None,
                "processing_task_id": None,
                "processing_owner": None,
            }
            if operator_id:
                reset_data["updated_by"] = operator_id
            updated_record = await KnowledgeFilesMapper().update_fields_if_status(
                kb_id=kb_id,
                file_id=file_id,
                allowed_statuses={FileStatus.INDEXING},
                data=reset_data,
                **owner_filter,
            )
            if updated_record is None and processing_owner is not None:
                raise asyncio.CancelledError("File processing owner was lost")
            raise ValueError("File has not been parsed yet (no markdown_file)")

        logger.debug(f"[index_file] file_id={file_id}, processing_params={params}")

        try:
            chunk_parser_config = dict(params.get("chunk_parser_config") or {})
            chunk_parser_config.setdefault("embed_model_id", (await system_options.get())["embed_model"])
            params["chunk_parser_config"] = chunk_parser_config
            # Read markdown
            markdown_content = await self._read_markdown_from_minio(file_meta["markdown_file"])
            filename = file_meta.get("filename")

            # Split
            chunks = await asyncio.to_thread(
                self._split_text_into_chunks,
                markdown_content,
                file_id,
                filename,
                params,
                self._get_embedding_function(embedding_model, sync=True),
            )
            logger.info(
                f"Split {filename} into {len(chunks)} chunks with params: "
                f"chunk_preset_id={params.get('chunk_preset_id')}, "
                f"chunk_parser_config={params.get('chunk_parser_config')}"
            )

            chunk_stats = self._calculate_chunk_stats(chunks)

            # Finish embedding before replacing an existing index. This keeps the old
            # index available when the external embedding service fails.
            embeddings: list = []
            if chunks:
                for start in range(0, len(chunks), MILVUS_CHUNK_EMBED_BATCH_SIZE):
                    texts = [chunk["content"] for chunk in chunks[start : start + MILVUS_CHUNK_EMBED_BATCH_SIZE]]
                    embeddings.extend(await embedding_function(texts))

            await self.delete_file_chunks_only(kb_id, file_id)

            for start in range(0, len(chunks), MILVUS_CHUNK_EMBED_BATCH_SIZE):
                batch_chunks = chunks[start : start + MILVUS_CHUNK_EMBED_BATCH_SIZE]
                batch_embeddings = embeddings[start : start + MILVUS_CHUNK_EMBED_BATCH_SIZE]
                await self._insert_chunks_to_stores(kb_id, file_id, collection, batch_chunks, batch_embeddings)

            logger.info(f"Indexed file {file_id} into Milvus")

            # Update status
            update_data = {
                "status": FileStatus.INDEXED,
                "error_message": None,
                "processing_task_id": None,
                "processing_owner": None,
                **chunk_stats,
            }
            if operator_id:
                update_data["updated_by"] = operator_id
            updated_record = await KnowledgeFilesMapper().update_fields_if_status(
                file_id=file_id,
                kb_id=kb_id,
                allowed_statuses={FileStatus.INDEXING},
                data=update_data,
                **owner_filter,
            )
            if updated_record is None:
                raise asyncio.CancelledError("File processing owner was lost")
            return self._file_record_to_meta(updated_record)

        except (Exception, asyncio.CancelledError) as e:
            if isinstance(e, asyncio.CancelledError):
                current_task = asyncio.current_task()
                if current_task is not None and current_task.cancelling():
                    current_task.uncancel()
            error_msg = "File indexing was cancelled" if isinstance(e, asyncio.CancelledError) else str(e)
            logger.error(f"Indexing failed for {file_id}: {error_msg}")
            update_data = {
                "status": FileStatus.ERROR_INDEXING,
                "error_message": error_msg,
                "processing_task_id": None,
                "processing_owner": None,
            }
            if operator_id:
                update_data["updated_by"] = operator_id
            updated_record = await KnowledgeFilesMapper().update_fields_if_status(
                file_id=file_id,
                kb_id=kb_id,
                allowed_statuses={FileStatus.INDEXING},
                data=update_data,
                **owner_filter,
            )
            if updated_record is None and processing_owner is not None:
                raise asyncio.CancelledError("File processing owner was lost")
            raise

    async def delete_file_chunks_only(self, kb_id: str, file_id: str) -> None:
        """仅删除文件的chunks数据，保留元数据（用于更新操作）"""
        chunk_repo = KnowledgeChunkMapper()
        if await chunk_repo.count_graph_indexed_by_file_id(file_id):

            try:
                await MilvusGraphService().delete_file_graph(kb_id, file_id)
            except Exception as e:
                logger.error(f"Failed to delete graph data for file {file_id}: {e}")
                raise
        collection = await self._get_existing_milvus_collection(kb_id)

        if collection:
            # 先查询文件是否存在，避免不必要的删除操作
            try:
                await self._delete_file_chunks_from_milvus(collection, file_id)
            except Exception as e:
                logger.error(f"Error checking file existence in Milvus: {e}")
                raise
        # 外部删除成功后再移除 chunk 事实，失败时保留可重试的元数据。
        await chunk_repo.delete_by_file_id(file_id)
        await KnowledgeFilesMapper().update_fields(
            file_id=file_id,
            kb_id=kb_id,
            data={"chunk_count": 0, "token_count": 0},
        )
