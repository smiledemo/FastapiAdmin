import asyncio
import os
import re
import threading
import time
import traceback
import weakref
from dataclasses import MISSING, dataclass, field, fields
from functools import partial
from typing import Any

from pymilvus import (
    AnnSearchRequest,
    Collection,
    CollectionSchema,
    DataType,
    FieldSchema,
    Function,
    FunctionType,
    WeightedRanker,
    connections,
    db,
    utility,
)

from app.ai_services.config.options import system_options
from app.core.logger import logger
from app.plugin.module_knowledge.base import FileStatus, KnowledgeBase
from app.plugin.module_knowledge.chunking.ragflow_like.dispatcher import chunk_markdown
from app.plugin.module_knowledge.chunking.ragflow_like.nlp import count_tokens
from app.plugin.module_knowledge.knowledge_chunk.crud import KnowledgeChunkMapper
from app.plugin.module_knowledge.knowledge_file.crud import KnowledgeFilesMapper
from app.plugin.module_knowledge.models.embed import build_embedding_model, select_embedding_model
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
MILVUS_QUERY_OFFLOAD_LIMIT = 8
_milvus_query_offload_semaphore_refs: dict[
    int,
    tuple[weakref.ReferenceType[asyncio.AbstractEventLoop], weakref.ReferenceType[asyncio.Semaphore]],
] = {}


def _get_milvus_query_offload_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    loop_id = id(loop)
    entry = _milvus_query_offload_semaphore_refs.get(loop_id)
    if entry is not None:
        loop_ref, semaphore_ref = entry
        semaphore = semaphore_ref()
        if loop_ref() is loop and semaphore is not None:
            return semaphore

    semaphore = asyncio.Semaphore(MILVUS_QUERY_OFFLOAD_LIMIT)

    def cleanup(ref, stale_loop_id=loop_id):
        current_entry = _milvus_query_offload_semaphore_refs.get(stale_loop_id)
        if current_entry is not None and current_entry[1] is ref:
            _milvus_query_offload_semaphore_refs.pop(stale_loop_id, None)

    _milvus_query_offload_semaphore_refs[loop_id] = (weakref.ref(loop), weakref.ref(semaphore, cleanup))
    return semaphore


async def _run_milvus_query_io(func, /, *args, **kwargs):
    semaphore = _get_milvus_query_offload_semaphore()
    await semaphore.acquire()
    task = asyncio.create_task(asyncio.to_thread(func, *args, **kwargs))

    def release_capacity(completed_task: asyncio.Task):
        semaphore.release()
        if not completed_task.cancelled():
            completed_task.exception()

    task.add_done_callback(release_capacity)
    return await asyncio.shield(task)


@dataclass(kw_only=True)  # 装饰器：将类转换为数据类，且自动生成常见方法，且只允许关键字参数
class MilvusRetrievalConfig:
    search_mode: str = field(
        default="vector",
        metadata={
            "label": "检索模式",
            "type": "select",
            "options": [{"value": "vector", "label": "向量检索", "description": "仅使用向量相似度检索"}],
            "description": "选择检索模式",
        },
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
                {"value": f"{info.model_provider_id}:{info.model_id}", "label": info.display_name or info.model_id, "description": f"重排序模型 - {info.model_type}"} for info in (rerank_models or [])
            ]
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
                raise RuntimeError(f"Failed to select Milvus database '{self.milvus_db}' with alias '{self.connection_alias}'") from e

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
                    raise RuntimeError(f"Collection {collection_name} does not support the required BM25 schema; run an explicit collection migration before indexing")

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
            description=(f"Knowledge base collection for {kb_id}; embedding_model={model_name}; embedding_dim={embedding_dim}; schema=v1"),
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
            return description[len(legacy_prefix) :]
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
            if function.type == FunctionType.BM25 and function.input_field_names == ["content"] and function.output_field_names == [CONTENT_SPARSE_FIELD]:
                return True
        return False

    @classmethod
    def get_query_params_config(cls, kb_id: str, **kwargs) -> dict:
        """获取 Milvus 知识库的查询参数配置"""
        return {"type": "milvus", "options": _retrieval_config_options(rerank_models=kwargs.get("rerank_models"))}

    @classmethod
    def get_default_query_params(cls, kb_id: str, **kwargs) -> dict[str, Any]:
        """从查询参数配置中提取默认值。"""
        config = cls.get_query_params_config(kb_id, **kwargs)
        defaults = {option["key"]: option["default"] for option in config.get("options", []) if "default" in option}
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

    def _split_text_into_chunks(self, text: str, file_id: str, filename: str, params: dict, embed_fn=None) -> list[dict]:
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

    async def _hydrate_chunk_sources(self, kb_id: str, chunks: list[dict]) -> list[dict]:
        """补充来源文件名，并过滤 PostgreSQL 中已不存在的孤儿向量。"""
        file_ids = sorted({str(file_id) for chunk in chunks if (file_id := (chunk.get("metadata") or {}).get("file_id"))})
        if not file_ids:
            return chunks
        filenames = await KnowledgeFilesMapper().get_filenames_by_file_ids(kb_id=kb_id, file_ids=file_ids)
        live_chunks = []
        for chunk in chunks:
            metadata = chunk.get("metadata")
            if not isinstance(metadata, dict):
                continue
            file_id = str(metadata.get("file_id") or "")
            if file_id not in filenames:
                continue
            metadata["source"] = filenames[file_id]
            live_chunks.append(chunk)
        return live_chunks

    async def _build_file_name_expr(self, kb_id: str, file_name: str | None) -> str | None:
        if not file_name:
            return None
        matched_file_ids = await KnowledgeFilesMapper().list_file_ids_by_filename_contains(kb_id=kb_id, filename_pattern=file_name)
        if not matched_file_ids:
            return 'file_id == "__no_matching_file__"'
        escaped_ids = [file_id.replace('"', '\\"') for file_id in matched_file_ids]
        if len(escaped_ids) == 1:
            return f'file_id == "{escaped_ids[0]}"'
        joined_ids = '", "'.join(escaped_ids)
        return f'file_id in ["{joined_ids}"]'

    @staticmethod
    def _build_chunk_from_hit(hit: Any, score: float, include_distances: bool, score_field: str | None = None) -> dict:
        entity = hit.entity
        metadata = {
            "source": "未知来源",
            "chunk_id": entity.get("chunk_id"),
            "file_id": entity.get("file_id"),
            "chunk_index": entity.get("chunk_index"),
        }
        chunk = {"content": entity.get("content", ""), "metadata": metadata, "score": float(score or 0.0)}
        if score_field:
            chunk[score_field] = float(score or 0.0)
        if include_distances:
            chunk["distance"] = hit.distance
        return chunk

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
        owner_filter = {"processing_task_id": processing_task_id, "processing_owner": processing_owner} if processing_task_id is not None and processing_owner is not None else {}

        claim_data = {
            "status": FileStatus.INDEXING,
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
            raise ValueError(f"Cannot index file with status '{current_status}'. File must be parsed first (status should be one of: {', '.join(allowed_statuses)})")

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
            logger.info(f"Split {filename} into {len(chunks)} chunks with params: chunk_preset_id={params.get('chunk_preset_id')}, chunk_parser_config={params.get('chunk_parser_config')}")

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
                "processing_params": params,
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

    async def aquery(
        self,
        query_text: str,
        kb_id: str,
        *,
        config: Any,
        agent_call: bool = False,
        **kwargs,
    ) -> list[dict]:
        """按照知识库持久化参数和本次覆盖参数检索 Milvus。

        本方法是知识库检索的主入口，支持三种检索模式（向量 / 关键词 / 混合），
        可选叠加图检索召回与重排序精排，最终返回排序后的 chunk 列表。

        Args:
            query_text: 用户的查询文本，向量检索时会被编码为查询向量，
                关键词检索时作为 BM25 的查询语句。
            kb_id: 知识库 ID，同时作为 Milvus 集合名称。
            config: 知识库持久化的检索配置对象，至少需包含
                ``embedding_model_spec``（embedding 模型规格）和
                ``query_options``（默认检索参数字典）。
            agent_call: 是否为 Agent 调用场景（当前未影响逻辑，预留标识）。
            **kwargs: 本次调用对检索参数的覆盖项，会与 ``config.query_options``
                合并，后者的同名键覆盖前者，实现“请求级参数 > 知识库默认参数”。

        Returns:
            list[dict]: 检索到的 chunk 列表，每个元素结构为
            ``{"content": str, "metadata": dict, "score": float, ...}``，
            按 score 降序排列，最多返回 ``final_top_k`` 条。无结果时返回空列表。
        """
        # 从持久化配置中取出 embedding 模型规格（形如 "provider_id:model_id"），
        # 用于获取/创建对应的 Milvus 集合（集合的向量维度必须与该模型匹配）
        embedding_model_spec = config.embedding_model_spec
        # 获取或创建（含加载到内存）该知识库对应的 Milvus 集合，内部有锁防并发重复创建
        collection = await self._get_or_create_milvus_collection(kb_id, embedding_model_spec)
        # 集合获取失败（如配置缺失或建库异常）则直接报错，无法继续检索
        if not collection:
            raise ValueError(f"Database {kb_id} not found")

        # 参数合并：知识库级默认参数 query_options 作为底，本次 kwargs 覆盖其上，
        # 形成“最终生效参数集”，后续所有检索行为均读取 merged_kwargs
        merged_kwargs = {**config.query_options, **kwargs}
        try:
            # 最终返回给调用方的 chunk 数量，至少为 1，避免非法 0/负值
            final_top_k = max(int(merged_kwargs.get("final_top_k", 10)), 1)
            # 相似度阈值，低于该值的结果会被过滤（向量与混合检索生效）
            similarity_threshold = float(merged_kwargs.get("similarity_threshold", 0.2))
            # 是否在结果中附带原始 distance（Milvus 返回的距离/分数）
            include_distances = bool(merged_kwargs.get("include_distances", True))
            # 检索模式：vector(向量) / keyword(关键词/BM25) / hybrid(混合)
            # 非法值统一回退为 vector，保证健壮性
            search_mode = str(merged_kwargs.get("search_mode", "vector")).lower()
            if search_mode not in {"vector", "keyword", "hybrid"}:
                search_mode = "vector"

            # 是否启用重排序精排
            use_reranker = bool(merged_kwargs.get("use_reranker", False))
            # 是否启用图检索（实体/三元组扩散召回）
            use_graph_retrieval = bool(merged_kwargs.get("use_graph_retrieval", False))
            # 召回阶段保留的候选数量：当启用重排序或图检索时，需要召回更多候选
            # （recall_top_k >= final_top_k），以便精排/融合后仍能选出高质量结果；
            # 否则召回数等于最终返回数，减少不必要的检索开销
            recall_top_k = max(int(merged_kwargs.get("recall_top_k", 50)), final_top_k) if use_reranker or use_graph_retrieval else final_top_k
            # 若调用方指定了 file_name 过滤，则按文件名模糊匹配出 file_id 列表，
            # 构造 Milvus 的过滤表达式（如 'file_id in ["a","b"]'）；未指定时为 None（不过滤）
            file_expr = await self._build_file_name_expr(kb_id, merged_kwargs.get("file_name"))
            if file_expr:
                logger.debug(f"Using filter expression: {file_expr}")
            # 检索时从 Milvus 回传的字段：文本内容、chunk_id、file_id、chunk 在文件中的序号
            output_fields = ["content", "chunk_id", "file_id", "chunk_index"]
            # 累积本次检索召回的所有 chunk（含向量/关键词/混合/图检索各路结果）
            retrieved_chunks: list[dict] = []

            # embedding 模型信息与实例仅在需要向量化时加载（向量/混合模式），
            # 关键词模式无需向量化，避免不必要的模型初始化开销
            embedding_info = None
            embedding_model = None
            if search_mode in {"vector", "hybrid"}:
                # 构建实际的 embedding 模型实例（封装调用远端/本地推理）
                embedding_model = await select_embedding_model(embedding_model_spec)
                # 将查询文本编码为向量；返回 list[list[float]]，取第一条作为查询向量
                query_embedding = await self._get_embedding_function(embedding_model)([query_text])

            # ---------- 分支一：纯向量检索 ----------
            if search_mode == "vector":
                # 通过 _run_milvus_query_io 把同步的 collection.search 放到线程执行，
                # 并用信号量限制并发查询数，避免阻塞事件循环或压垮 Milvus
                results = await _run_milvus_query_io(
                    collection.search,
                    # 查询向量（一个列表，对应一个查询）
                    data=query_embedding,
                    # 指定在稠密向量字段 embedding 上做 ANN 检索
                    anns_field="embedding",
                    # 检索参数：余弦相似度 + IVF_FLAT 索引的 nprobe（探测聚类数，越大越准越慢）
                    param={"metric_type": VECTOR_METRIC_TYPE, "params": {"nprobe": 10}},
                    # 召回数量
                    limit=recall_top_k,
                    # 文件过滤表达式（可选）
                    expr=file_expr,
                    # 回传字段
                    output_fields=output_fields,
                )
                # results 为按查询分组的二维结构，results[0] 即第一个查询的命中列表
                if results and results[0]:
                    for hit in results[0]:
                        # Milvus 余弦度量下 distance 即相似度分数
                        similarity = float(hit.distance or 0.0)
                        # 低于阈值的命中被丢弃，保证结果质量
                        if similarity >= similarity_threshold:
                            retrieved_chunks.append(self._build_chunk_from_hit(hit, similarity, include_distances))
            # ---------- 分支二：纯关键词检索（BM25） ----------
            elif search_mode == "keyword":
                # BM25 召回数量，默认与 recall_top_k 一致，至少为 1
                bm25_top_k = max(int(merged_kwargs.get("bm25_top_k", recall_top_k)), 1)
                results = await _run_milvus_query_io(
                    collection.search,
                    # 关键词模式直接传原始查询文本，Milvus 内置分词器处理
                    data=[query_text],
                    # 在稀疏向量字段 content_sparse 上做 BM25 检索
                    anns_field=CONTENT_SPARSE_FIELD,
                    param={
                        "metric_type": "BM25",
                        # drop_ratio_search：检索时丢弃低分稀疏项的比例，越大越快但召回略降
                        "params": {"drop_ratio_search": float(merged_kwargs.get("bm25_drop_ratio_search", 0.0))},
                    },
                    limit=bm25_top_k,
                    expr=file_expr,
                    output_fields=output_fields,
                )
                if results and results[0]:
                    for hit in results[0]:
                        # 关键词模式不做相似度阈值过滤，全部保留，分数写入 bm25_score 字段
                        retrieved_chunks.append(self._build_chunk_from_hit(hit, hit.distance, include_distances, score_field="bm25_score"))
            # ---------- 分支三：混合检索（向量 + BM25 加权融合） ----------
            else:
                # 构造向量子检索请求：稠密向量 + 余弦度量，单独召回 recall_top_k 条
                vector_request = AnnSearchRequest(
                    data=query_embedding,
                    anns_field="embedding",
                    param={"metric_type": VECTOR_METRIC_TYPE, "params": {"nprobe": 10}},
                    limit=recall_top_k,
                    expr=file_expr,
                )
                # 构造 BM25 子检索请求：稀疏向量字段，单独召回指定数量
                # 作用：使用 query_text 在 CONTENT_SPARSE_FIELD 字段上做 BM25 稀疏关键词召回。
                # 参数说明：
                # - data=[query_text]：BM25 检索输入文本列表；这里传入单条查询文本。
                # - anns_field=CONTENT_SPARSE_FIELD：集合中稀疏向量字段名，指定 BM25 稀疏表示所在字段。
                # - param：BM25 稀疏检索参数字典。metric_type="BM25" 指定使用 BM25 度量/检索方式；params.drop_ratio_search 表示搜索时丢弃低权重词的比例，从 merged_kwargs 读取，默认 0.0 表示不丢弃。
                # - limit：BM25 子检索召回数量；优先读 bm25_top_k，否则用 recall_top_k；max(..., 1) 保证至少召回 1 条。
                # - expr=file_expr：与向量检索相同的标量过滤条件，保证两路候选范围一致。
                # 返回：AnnSearchRequest 实例，表示一路 BM25 稀疏检索请求。
                bm25_request = AnnSearchRequest(
                    data=[query_text],
                    anns_field=CONTENT_SPARSE_FIELD,
                    param={
                        "metric_type": "BM25",
                        "params": {"drop_ratio_search": float(merged_kwargs.get("bm25_drop_ratio_search", 0.0))},
                    },
                    limit=max(int(merged_kwargs.get("bm25_top_k", recall_top_k)), 1),
                    expr=file_expr,
                )
                # 调用 hybrid_search，用 WeightedRanker 按权重融合两路结果排名
                # 顺序对应 [vector_weight, bm25_weight]，权重越大该路结果对最终排序影响越大
                results = await _run_milvus_query_io(
                    collection.hybrid_search,
                    reqs=[vector_request, bm25_request],
                    rerank=WeightedRanker(
                        float(merged_kwargs.get("vector_weight", 0.7)),
                        float(merged_kwargs.get("bm25_weight", 0.3)),
                    ),
                    limit=recall_top_k,
                    output_fields=output_fields,
                )
                if results and results[0]:
                    for hit in results[0]:
                        # 混合检索 distance 为加权融合后的综合分数
                        score = float(hit.distance or 0.0)
                        # 同样按相似度阈值过滤
                        if score >= similarity_threshold:
                            retrieved_chunks.append(self._build_chunk_from_hit(hit, score, include_distances, score_field="hybrid_score"))

            # ---------- 可选：图检索召回与排名融合 ----------
            # 图检索基于知识图谱的实体/三元组扩散（PPR），从语义关联角度补充召回
            if use_graph_retrieval:
                # 通过 Query 召回实体与三元组，构造 PPR 种子权重，扩散得到关联 chunk
                graph_chunks = await self._retrieve_graph_chunks(query_text, kb_id, retrieved_chunks, merged_kwargs, embedding_model_spec)
                if graph_chunks:
                    # 用 RRF 思路将向量/关键词召回与图召回按权重融合排序
                    retrieved_chunks = self._fuse_chunk_rankings(retrieved_chunks, graph_chunks, float(merged_kwargs.get("graph_weight", 1.0)))
            # 召回为空则直接返回，避免后续无意义处理
            if not retrieved_chunks:
                return []

            # 补充来源文件名，并过滤掉 PostgreSQL 中已不存在的“孤儿向量”
            retrieved_chunks = await self._hydrate_chunk_sources(kb_id, retrieved_chunks)
            # 未启用重排序时，直接截断到 final_top_k 返回（已按召回分数排序）
            if not use_reranker:
                return retrieved_chunks[:final_top_k]

            # ---------- 可选：重排序精排 ----------
            # 启用重排序时必须指定 reranker 模型（格式同 embedding spec）
            reranker_model = merged_kwargs.get("reranker_model")
            if not reranker_model:
                raise ValueError("Reranker model must be specified when use_reranker=True")
            try:
                # 延迟导入，避免未使用重排时加载该模块的开销
                from app.plugin.module_knowledge.models.rerank import get_reranker

                # 获取重排序模型实例
                reranker = await get_reranker(reranker_model)
                try:
                    rerank_start = time.time()
                    # 计算 query 与每个 chunk 文本的语义相关性分数，normalize=True 归一化到 [0,1]
                    scores = await reranker.acompute_score([query_text, [chunk["content"] for chunk in retrieved_chunks]], normalize=True)
                    # 将重排分数回填到每个 chunk
                    for chunk, rerank_score in zip(retrieved_chunks, scores):
                        chunk["rerank_score"] = float(rerank_score)
                    # 按重排分数降序排序（回退到原 score 兜底）
                    retrieved_chunks.sort(key=lambda item: item.get("rerank_score", item.get("score", 0.0)), reverse=True)
                    logger.info(f"Reranking completed for {kb_id} in {time.time() - rerank_start:.3f}s with model {reranker_model}")
                finally:
                    # 释放重排模型持有的资源（连接/会话等）
                    await reranker.aclose()
            except Exception as exc:
                # 重排失败时降级：保留原召回分数排序，不中断检索流程
                logger.error(f"Reranking failed: {exc}, falling back to retrieval scores")
            # 截断到最终返回数量后返回
            return retrieved_chunks[:final_top_k]
        except Exception as exc:
            # 兜底异常处理：记录错误与堆栈后向上抛出，由调用方决定如何响应
            logger.error(f"Milvus query error: {exc}, {traceback.format_exc()}")
            raise

    async def _retrieve_graph_chunks(
        self,
        query_text: str,
        kb_id: str,
        base_chunks: list[dict],
        query_params: dict[str, Any],
        embedding_model_spec: str | None,
    ) -> list[dict]:
        """基于知识图谱补充召回与查询相关的文本分块。

        检索分为三步：先在 Milvus 中分别召回相关实体和三元组，再结合普通
        chunk 召回结果构造 PPR 种子，最后在 Neo4j 子图上执行个性化 PageRank，
        将排名靠前的 Chunk 节点转换成与普通检索一致的结果结构。

        图检索是增强链路：未配置 embedding 模型、没有可用种子或任一环节异常时
        均返回空列表，由调用方继续使用普通向量/BM25 召回结果。
        """
        try:
            # 延迟导入，避免未启用图检索时加载图服务及其相关依赖。
            from app.plugin.module_knowledge.graphs.milvus_graph_service import MilvusGraphService
            from app.plugin.module_knowledge.graphs.milvus_graph_vector_store import MilvusGraphVectorStore

            # 实体、三元组向量检索均依赖与主检索相同的 embedding 模型。
            if not embedding_model_spec:
                return []

            vector_store = MilvusGraphVectorStore()
            # 两个集合互不依赖，并发查询可减少图召回阶段的整体延迟。
            entity_hits, triple_hits = await asyncio.gather(
                vector_store.search_entities(
                    kb_id=kb_id,
                    query_text=query_text,
                    embedding_model_spec=embedding_model_spec,
                    top_k=max(int(query_params.get("graph_entity_top_k", 10)), 1),
                ),
                vector_store.search_triples(
                    kb_id=kb_id,
                    query_text=query_text,
                    embedding_model_spec=embedding_model_spec,
                    top_k=max(int(query_params.get("graph_triple_top_k", 10)), 1),
                ),
            )
            # 实体命中、三元组端点及普通召回 chunk 所关联的实体共同组成 PPR 重启种子。
            seed_weights = await self._build_graph_seed_weights(kb_id, base_chunks, entity_hits, triple_hits)
            if not seed_weights:
                return []

            # 从种子实体向邻接实体和 Chunk 节点扩散，返回按 PPR 分数降序排列的 chunk_id。
            graph_scores = await MilvusGraphService().query_and_rank_chunks_by_ppr(
                kb_id,
                seed_weights,
                max_nodes=max(int(query_params.get("graph_max_nodes", 10000)), 1),
                top_k=max(int(query_params.get("graph_top_k", 20)), 1),
                damping=float(query_params.get("ppr_damping", 0.85)),
            )
            # 图中仅保存检索所需标识，完整文本与文件元数据仍以 PostgreSQL 记录为准。
            chunks = await KnowledgeChunkMapper().list_by_chunk_ids([chunk_id for chunk_id, _ in graph_scores])
            score_by_chunk_id = dict(graph_scores)
            # 转换成统一的 chunk 结构，供后续 RRF 与普通召回结果融合。
            return [self._build_chunk_from_record(chunk, score_by_chunk_id[chunk.chunk_id], "graph_score") for chunk in chunks]
        except Exception as exc:
            # 图检索失败不应影响主检索链路，记录原因后降级为空结果。
            logger.error(f"Graph retrieval failed for {kb_id}: {exc}")
            return []

    async def _build_graph_seed_weights(
        self,
        kb_id: str,
        base_chunks: list[dict],
        entity_hits: list[dict[str, Any]],
        triple_hits: list[dict[str, Any]],
    ) -> dict[str, float]:
        seed_weights: dict[str, float] = {}

        def add_seed(entity_id: str | None, score: float, weight: float) -> None:
            if entity_id:
                seed_weights[entity_id] = seed_weights.get(entity_id, 0.0) + max(float(score or 0.0), 0.0) * weight

        for hit in entity_hits:
            add_seed(hit.get("id"), hit.get("score", 0.0), 1.0)
        for hit in triple_hits:
            score = float(hit.get("score") or 0.0)
            add_seed(hit.get("source_id"), score, 0.8)
            add_seed(hit.get("target_id"), score, 0.8)

        chunk_scores = {chunk.get("metadata", {}).get("chunk_id"): float(chunk.get("score") or 0.0) for chunk in base_chunks if chunk.get("metadata", {}).get("chunk_id")}
        if chunk_scores:
            chunks = await KnowledgeChunkMapper().list_by_chunk_ids(list(chunk_scores))
            for chunk in chunks:
                for entity_id in chunk.ent_ids or []:
                    add_seed(entity_id, chunk_scores.get(chunk.chunk_id, 0.0), 0.3)
        total = sum(seed_weights.values())
        return {entity_id: weight / total for entity_id, weight in seed_weights.items()} if total > 0 else {}

    @staticmethod
    def _build_chunk_from_record(chunk: Any, score: float, score_field: str | None = None) -> dict:
        result = {
            "content": chunk.content,
            "metadata": {
                "source": "未知来源",
                "chunk_id": chunk.chunk_id,
                "file_id": chunk.file_id,
                "chunk_index": chunk.chunk_index,
            },
            "score": float(score or 0.0),
        }
        if score_field:
            result[score_field] = float(score or 0.0)
        return result

    @staticmethod
    def _fuse_chunk_rankings(base_chunks: list[dict], graph_chunks: list[dict], graph_weight: float) -> list[dict]:
        fused: dict[str, dict[str, Any]] = {}

        def merge_chunk(chunk: dict, rank: int, weight: float, source: str) -> None:
            chunk_id = chunk.get("metadata", {}).get("chunk_id")
            if not chunk_id:
                return
            existing = fused.setdefault(chunk_id, {**chunk, "fusion_score": 0.0, "fusion_sources": []})
            existing["fusion_score"] += weight / (60.0 + rank)
            existing["score"] = existing["fusion_score"]
            existing["fusion_sources"].append(source)
            if source == "graph" and "graph_score" in chunk:
                existing["graph_score"] = chunk["graph_score"]

        for rank, chunk in enumerate(base_chunks, 1):
            merge_chunk(chunk, rank, 1.0, "chunk")
        for rank, chunk in enumerate(graph_chunks, 1):
            merge_chunk(chunk, rank, max(graph_weight, 0.0), "graph")
        return sorted(fused.values(), key=lambda item: item.get("fusion_score", 0.0), reverse=True)

    async def delete_file_chunks_only(self, kb_id: str, file_id: str) -> None:
        """仅删除文件的chunks数据，保留元数据（用于更新操作）"""
        chunk_repo = KnowledgeChunkMapper()
        if await chunk_repo.count_graph_indexed_by_file_id(file_id):
            try:
                from app.plugin.module_knowledge.graphs.milvus_graph_service import MilvusGraphService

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
