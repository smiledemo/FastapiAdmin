
import asyncio
import os
import time
from abc import ABC, abstractmethod

import httpx
import requests

from app.core.exceptions import CustomException
from app.core.logger import logger
from app.plugin.module_model_provider.model_provider.crud import ModelProviderMapper
from app.utils import get_docker_safe_url, hashstr

EMBEDDING_RATE_LIMIT_MAX_RETRIES = 10
EMBEDDING_TRANSIENT_MAX_RETRIES = 2
EMBEDDING_RETRY_MAX_DELAY_SECONDS = 10.0
EMBEDDING_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}

class BaseEmbeddingModel(ABC):

    def __init__(
        self,
        model=None,        # 模型名称或ID（推荐使用）
        name=None,         # 模型名称（备选，与model等效）
        dimension=None,    # 嵌入向量的维度，如 768、1536 等
        url=None,          # 模型服务地址（备选，与base_url等效）
        base_url=None,     # 模型服务地址（推荐使用，优先级高于url）
        api_key=None,      # API密钥，可以是实际值或环境变量名
        model_id=None,     # 模型ID（备选，与model等效）
        batch_size=40,     # 批量处理时每批次最多包含的文本条数
    ):
        base_url = base_url or url
        self.model = model or name or model_id
        self.dimension = dimension
        self.base_url = get_docker_safe_url(base_url)
        self.api_key = os.getenv(api_key, api_key)
        self.batch_size = int(batch_size or 40)
        self.embed_state = {}

    # ---- 抽象方法：同步编码 ----
    @abstractmethod
    def encode(self, message: list[str] | str) -> list[list[float]]:
        """
        将文本编码为向量（同步方法）。
        
        这是子类必须实现的抽象方法，具体编码逻辑由不同模型子类（如 OpenAI、Ollama 等）实现。
        
        参数：
            message: 单个文本字符串或文本列表
                    - str: 编码单条文本
                    - list[str]: 批量编码多条文本
        
        返回：
            list[list[float]]: 向量列表，每个向量是一个浮点数列表
                            与输入一一对应
        """
        raise NotImplementedError("Subclasses must implement this method")

    # ---- 查询编码方法 ----
    def encode_queries(self, queries: list[str] | str) -> list[list[float]]:
        """
        编码查询文本（同步方法）。
        
        与通用 encode 方法功能相同，但语义上用于表示"查询"而非"文档"。
        在检索增强生成（RAG）场景中，查询和文档有时会使用不同的编码策略，
        此方法为子类提供了重写的扩展点。
        
        参数：
            queries: 查询文本或查询文本列表
        
        返回：
            查询文本的向量列表
        """
        return self.encode(queries)

    # ---- 抽象方法：异步编码 ----
    @abstractmethod
    async def aencode(self, message: list[str] | str) -> list[list[float]]:
        """
        将文本编码为向量（异步方法）。
        
        子类必须实现此方法，用于支持异步并发请求，提高 I/O 密集型场景的效率。
        例如在 Web 服务中，异步请求可以同时发起多个编码任务。
        
        参数：
            message: 单个文本字符串或文本列表
        
        返回：
            向量列表
        """
        raise NotImplementedError("Subclasses must implement this method")

    # ---- 异步查询编码方法 ----
    async def aencode_queries(self, queries: list[str] | str) -> list[list[float]]:
        """
        编码查询文本（异步方法）。
        
        与 aencode 功能相同，但语义上用于查询场景。
        
        参数：
            queries: 查询文本或查询文本列表
        
        返回：
            查询文本的向量列表
        """
        return await self.aencode(queries)

    # ---- 同步批量编码 ----
    def batch_encode(self, messages: list[str], batch_size: int | None = None) -> list[list[float]]:
        """
        批量编码文本列表（同步方法），支持进度追踪。
        
        当文本数量超过 batch_size 时，自动分批处理，减少单次请求压力。
        同时会记录处理进度到 embed_state 字典中，方便监控长时间任务。
        
        参数：
            messages: 需要编码的文本列表（必须是列表，不支持单个字符串）
            batch_size: 每批次处理的数量，不传则使用实例默认的 self.batch_size
        
        返回：
            所有文本的向量列表
        """
        # 确定批次大小：优先使用传入的，否则使用实例默认值
        batch_size = batch_size or self.batch_size
        data = []  # 存储所有编码结果
        task_id = None  # 任务标识，用于进度追踪
        
        # 如果文本总数超过单批次大小，创建进度追踪任务
        if len(messages) > batch_size:
            # hashstr 将文本列表哈希为唯一标识，用于追踪该批次任务
            task_id = hashstr(messages)
            # 初始化进度状态
            self.embed_state[task_id] = {
                "status": "in-progress",  # 任务状态：进行中
                "total": len(messages),   # 总文本数量
                "progress": 0             # 当前已处理数量
            }

        # 分批处理：按 batch_size 切分消息列表
        for i in range(0, len(messages), batch_size):
            # 获取当前批次的文本切片
            group_msg = messages[i : i + batch_size]
            # 记录日志，方便监控进度
            logger.info(f"Encoding [{i}/{len(messages)}] messages (bsz={batch_size})")
            # 调用子类的 encode 方法编码当前批次
            response = self.encode(group_msg)
            # 将当前批次的结果添加到总结果中
            data.extend(response)
            # 如果有任务追踪，更新已处理数量
            if task_id:
                self.embed_state[task_id]["progress"] = i + len(group_msg)

        # 所有批次处理完成，更新任务状态为已完成
        if task_id:
            self.embed_state[task_id]["status"] = "completed"

        return data

    # ---- 异步批量编码 ----
    async def abatch_encode(self, messages: list[str], batch_size: int | None = None) -> list[list[float]]:
        """
        批量编码文本列表（异步方法），支持进度追踪。
        
        功能与 batch_encode 相同，但使用异步方式执行，适合高并发场景。
        
        参数：
            messages: 需要编码的文本列表
            batch_size: 每批次处理的数量，不传则使用实例默认值
        
        返回：
            所有文本的向量列表
        """
        batch_size = batch_size or self.batch_size
        data = []
        task_id = None
        
        # 创建进度追踪（逻辑同同步版本）
        if len(messages) > batch_size:
            task_id = hashstr(messages)
            self.embed_state[task_id] = {
                "status": "in-progress",
                "total": len(messages),
                "progress": 0
            }

        # 异步分批处理
        for i in range(0, len(messages), batch_size):
            group_msg = messages[i : i + batch_size]
            logger.info(f"Async encoding [{i}/{len(messages)}] messages (bsz={batch_size})")
            # 调用异步编码方法 aencode，使用 await 等待异步结果
            res = await self.aencode(group_msg)
            data.extend(res)
            if task_id:
                self.embed_state[task_id]["progress"] = i + len(group_msg)

        if task_id:
            self.embed_state[task_id]["status"] = "completed"

        return data

    # ---- 连接测试方法 ----
    async def test_connection(self) -> tuple[bool, str]:
        """
        测试模型服务连接是否正常（异步方法）。
        
        通过发送一个简单的测试请求（"Hello world"）来验证：
        1. 网络连接是否通畅
        2. API 密钥是否有效
        3. 返回的向量维度是否与配置一致
        
        返回：
            tuple[bool, str]: (是否成功, 状态信息)
            - 成功: (True, "连接正常")
            - 失败: (False, 错误描述信息)
        """
        try:
            # 发送测试请求："Hello world"
            embeddings = await self.aencode(["Hello world"])
            
            # ---- 验证向量维度 ----
            # 如果配置了 dimension，检查实际返回的向量维度是否匹配
            if self.dimension not in (None, ""):
                # 获取第一个向量的维度（如果结果不为空）
                actual_dimension = len(embeddings[0]) if embeddings else 0
                expected_dimension = int(self.dimension)
                # 维度不匹配则返回错误
                if actual_dimension != expected_dimension:
                    return False, f"Embedding 维度不一致：配置 {expected_dimension}，实际 {actual_dimension}"
            
            # 所有检查通过，连接正常
            return True, "连接正常"
            
        except Exception as e:
            # 捕获所有异常（网络错误、认证失败、超时等）
            error_msg = str(e)
            # 添加友好的调试提示，帮助用户检查 URL 配置
            error_msg += f", maybe you can check the `{self.base_url}` end with /embeddings as examples."
            logger.error(error_msg)
            return False, error_msg

class OtherEmbedding(BaseEmbeddingModel):
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def build_payload(self, message: list[str] | str) -> dict:
        """构建 API 请求的 JSON 数据体（Payload）。"""
        return {"model": self.model, "input": message}
    
    @staticmethod
    def _retry_delay_seconds(retry_index: int, retry_after: str | None = None) -> float:
        """
        计算重试等待时间（秒），支持指数退避和服务器指定延迟。
    
        当请求失败需要重试时，这个函数决定等待多久再发起下一次请求。
        采用两种策略：
        1. 如果服务器返回了 Retry-After 头，优先使用该值（但不超过最大限制）
        2. 否则使用指数退避策略：2^(n-1) 秒（n 为重试次数）
        
        参数：
            retry_index: 当前重试次数（从 1 开始，1 表示第一次重试）
            retry_after: 服务器返回的 Retry-After 值（字符串格式的秒数），
                        例如 "5" 表示建议等待 5 秒后再试
        
        返回：
            float: 建议的等待时间（秒），范围在 0 到 EMBEDDING_RETRY_MAX_DELAY_SECONDS 之间
        """
        if retry_after:
            try:
                return min(float(retry_after), EMBEDDING_RETRY_MAX_DELAY_SECONDS)
            except ValueError:
                pass
        return min(float(2 ** (retry_index - 1)), EMBEDDING_RETRY_MAX_DELAY_SECONDS)
    
    def _prepare_retry(
        self,
        message: list[str] | str,
        *,
        retry_index: int,
        response=None,
        error: Exception | None = None,
    ) -> tuple[int, float] | None:
        """
        准备重试逻辑：判断是否需要重试，并计算下一次重试的延迟时间。
        参数：
        message: 请求的原始文本（用于日志记录）
        retry_index: 当前重试索引（0=第一次请求，1=第一次重试，以此类推）
        response: HTTP 响应对象（如果请求失败但有响应）
        error: 异常对象（如果请求因异常失败）
    
        返回：
        tuple[int, float] | None:
            - 如果应该重试，返回 (下一次重试索引, 延迟秒数)
            - 如果不应该重试，返回 None
        """
        status_code = getattr(response, "status_code", None)
        response_text = str(getattr(response, "text", "") or "")
        messages = [message] if isinstance(message, str) else message

        if status_code == 400 and response is not None:
            logger.warning(
                "Embedding request returned 400 Bad Request: "
                f"model={self.model}, base_url={self.base_url}, input_count={len(messages)}, "
                f"input_lengths={[len(item) for item in messages]}, body={response_text[:2000]}"
            )

        if status_code == 429:
            max_retries = EMBEDDING_RATE_LIMIT_MAX_RETRIES
        elif status_code in EMBEDDING_RETRYABLE_STATUS_CODES or status_code is None:
            max_retries = EMBEDDING_TRANSIENT_MAX_RETRIES
        else:
            max_retries = 0
        if retry_index >= max_retries:
            return None

        next_retry_index = retry_index + 1
        retry_after = response.headers.get("Retry-After") if response is not None else None
        delay = self._retry_delay_seconds(next_retry_index, retry_after)
        reason = f"status={status_code}" if status_code is not None else f"error={type(error).__name__}"
        logger.warning(
            "Retrying embedding request: "
            f"{reason}, model={self.model}, base_url={self.base_url}, "
            f"retry={next_retry_index}/{max_retries}, delay={delay:.1f}s, "
            f"input_count={len(messages)}, body={response_text[:1000]}"
        )
        return next_retry_index, delay
    
    @staticmethod
    def _extract_embeddings(result: dict) -> list[list[float]]:
        """
        从 API 响应中提取嵌入向量（静态方法）。
    
        解析嵌入服务返回的 JSON 响应，提取其中的向量数据。
        不同的 API 提供商可能有不同的响应格式，子类可以重写此方法适配。
        
        参数：
            result: API 响应的字典，预期格式为：
                    {
                        "data": [
                            {"embedding": [0.1, 0.2, ...]},
                            {"embedding": [0.3, 0.4, ...]},
                            ...
                        ]
                    }
        
        返回：
            list[list[float]]: 提取的向量列表，每个向量是一个浮点数数组
        # 返回: [[0.123, -0.456, 0.789], [0.234, -0.567, 0.890]]
        """
        if not isinstance(result, dict) or "data" not in result:
            raise CustomException(msg=f"Embedding failed: Invalid response format {result}")
        return [item["embedding"] for item in result["data"]]
    
    def encode(self, message: list[str] | str) -> list[list[float]]:
        """
        同步编码方法：将文本转换为向量（带自动重试机制）。
        """
        payload = self.build_payload(message)
        retry_index = 0
        while True:
            try:
                response = requests.post(self.base_url, json=payload, headers=self.headers, timeout=60)
                response.raise_for_status()
                return self._extract_embeddings(response.json())
            except requests.RequestException as e:
                retry = self._prepare_retry(
                    message,
                    retry_index=retry_index,
                    response=getattr(e, "response", None),
                    error=e,
                )
                if retry:
                    retry_index, delay = retry
                    time.sleep(delay)
                    continue
                raise CustomException(msg=f"Embedding request failed: {e}")
            
    async def aencode(self, message: list[str] | str) -> list[list[float]]:
        """
        异步从 API 响应中提取嵌入向量（静态方法）。
        """
        payload = self.build_payload(message)
        async with httpx.AsyncClient() as client:
            retry_index = 0
            while True:
                try:
                    response = await client.post(self.base_url, json=payload, headers=self.headers, timeout=60)
                    response.raise_for_status()
                    return self._extract_embeddings(response.json())
                except httpx.HTTPStatusError as e:
                    retry = self._prepare_retry(
                        message,
                        retry_index=retry_index,
                        response=e.response,
                        error=e,
                    )
                    if retry:
                        retry_index, delay = retry
                        await asyncio.sleep(delay)
                        continue
                    raise
                except httpx.RequestError as e:
                    retry = self._prepare_retry(message, retry_index=retry_index, error=e)
                    if retry:
                        retry_index, delay = retry
                        await asyncio.sleep(delay)
                        continue
                    raise CustomException(msg=f"Embedding async request failed: {e}, {payload}, {self.base_url=}")

async def get_embedding_model_info_by_id(model_id: str) -> dict:
    """从数据库读取向量模型配置。"""
    info = await ModelProviderMapper.get_model_info(model_id)
    if not info:
        raise ValueError(f"Unknown embedding model spec: {model_id}")
    if info.model_type != "embedding":
        raise ValueError(f"Model {model_id} is not an embedding model (type={info.model_type})")

    logger.info(f"Loaded embedding model info for {model_id}")
    return {
        "name": info.model_id,
        "display_name": info.display_name,
        "dimension": info.dimension,
        "base_url": info.base_url,
        "api_key": info.api_key,
        "model_id": info.spec,
        "batch_size": info.batch_size,
    }


def build_embedding_model(info):
    """根据已查询的模型元数据创建 embedding 客户端。

    该方法不访问数据库，供已经在异步层取得 ``ModelInfo`` 的调用方使用，
    从而避免在线程中的同步代码误调用异步数据库查询。

    Args:
        info: ``ModelProviderMapper.get_model_info`` 返回的模型元数据。

    Returns:
        配置完成的 ``OtherEmbedding`` 客户端。
    """
    if not info:
        raise ValueError("Embedding model metadata is required")

    if info.model_type != "embedding":
        raise ValueError(f"Model {info.model_id} is not an embedding model (type={info.model_type})")

    logger.info(f"Selecting embedding model: {info.model_id} (provider_type={info.provider_type})")
    return OtherEmbedding(
        model=info.model_id,
        base_url=info.base_url,
        api_key=info.api_key,
        dimension=info.dimension,
        batch_size=info.batch_size,
    )


async def select_embedding_model(spec: str):
    """异步查询模型配置并创建 embedding 客户端。

    Args:
        spec: ``供应商ID:模型ID`` 格式的模型标识。

    Returns:
        配置完成的 embedding 客户端。
    """
    info = await ModelProviderMapper.get_model_info(spec)
    if not info:
        raise ValueError(f"Unknown embedding model spec: {spec}")
    return build_embedding_model(info)
