
import asyncio
from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from typing import Any

import aiohttp
import numpy as np

from app.core.exceptions import CustomException
from app.core.logger import logger
from app.plugin.module_model_provider.model_provider.crud import ModelProviderMapper
from app.utils import get_docker_safe_url


def sigmoid(x):
    return 1 / (1 + np.exp(-x))

class BaseReranker(ABC):
    def __init__(self, model_name, api_key, base_url, **kwargs):
        self.url = get_docker_safe_url(base_url)
        self.model = model_name
        self.api_key = api_key
        self.headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        self.session: aiohttp.ClientSession | None = None
        self.timeout = aiohttp.ClientTimeout(total=30)
        self.parameters: dict[str, Any] = dict(kwargs.get("parameters", {}))

    async def _ensure_session(self) -> None:
        """确保aiohttp会话已创建且未关闭"""
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(headers=self.headers, timeout=self.timeout)

    @abstractmethod
    def _build_payload(self, query: str, documents: list[str], max_length: int) -> dict[str, Any]:
        """
        构建请求payload（抽象方法，由子类实现）
        
        Args:
            query: 查询字符串
            documents: 待排序的文档列表
            max_length: 最大长度限制
        
        Returns:
            包含请求参数的字典
        """
        raise NotImplementedError

    @abstractmethod
    def _extract_results(self, result: dict[str, Any]) -> list[dict[str, Any]]:
        """
        从API响应中提取结果（抽象方法，由子类实现）
        
        Args:
            result: API返回的原始响应字典
        
        Returns:
            包含索引和相关性分数的条目列表
        """
        raise NotImplementedError

    async def acompute_score(
        self,
        sentence_pairs: Sequence[Sequence[str]],
        batch_size: int = 32,
        max_length: int = 512,
        normalize: bool = True,
    ) -> list[float]:
        """
        异步计算文档与查询的相关性分数
        
        Args:
            sentence_pairs: 包含[查询, 文档列表]的序列
            batch_size: 批量处理大小
            max_length: 最大长度限制
            normalize: 是否对分数进行归一化处理
        
        Returns:
            相关性分数列表
        """

        # sentence_pairs = [query, documents_list]
        # 例如：["什么是AI", ["文档1", "文档2", "文档3"]]
        if not sentence_pairs or len(sentence_pairs) < 2:
            return []

        # 提取查询和文档列表
        query, sentences = sentence_pairs[0], sentence_pairs[1]
        # 统一文档格式：将输入转换为列表
        # - 如果是字符串：包装成单元素列表 ["文档内容"]
        # - 如果是列表/元组等可迭代对象：转换为列表 ["文档1", "文档2", ...]
        documents = [sentences] if isinstance(sentences, str) else list(sentences)

        if not documents:
            return []

        # 确保会话已建立
        await self._ensure_session()

        all_scores: list[float] = []
        batch_size = max(1, int(batch_size))
        # 计算一共需要多少批
        total_batches = (len(documents) + batch_size - 1) // batch_size

        # 批次处理循环
        # range(0, len(documents), batch_size) 生成起始索引：0, batch_size, 2*batch_size, ...
        # enumerate(..., start=1) 为每个起始索引添加从1开始的批次号
        # batch_no: 批次序号（从1开始），start: 当前批次在原列表中的起始索引
        for batch_no, start in enumerate(range(0, len(documents), batch_size), start=1):
            # 切片获取当前批次的文档：从start到start+batch_size
            batch = documents[start : start + batch_size]
            try:
                # 调用批量重排序方法，获取当前批次的分数
                scores = await self._batch_rerank(query, batch, max_length=max_length)
                all_scores.extend(scores)
                logger.debug(f"Reranking batch {batch_no}/{total_batches} completed")
            except Exception as exc:
                logger.error(f"Reranking batch {batch_no} failed: {exc}")
                all_scores.extend([0.5] * len(batch))

        if normalize:
            all_scores = [float(sigmoid(score)) for score in all_scores]

        return all_scores

    async def _batch_rerank(self, query: str, documents: Iterable[str], max_length: int) -> list[float]:
        """执行批量重排序请求
        
        Args:
            query: 查询字符串
            documents: 文档迭代器
            max_length: 最大长度限制
        
        Returns:
            相关性分数列表
        
        Raises:
            TimeoutError: 请求超时
            aiohttp.ClientError: HTTP请求失败
        """
        docs = list(documents)
        if not docs:
            return []

        # 调用抽象方法构建请求体
        payload = self._build_payload(query, docs, max_length)

        await self._ensure_session()
        if self.session is None:
            raise CustomException("rerank ensure_session 初始化失败")

        try:
            # 使用会话发送POST请求，传入JSON数据
            async with self.session.post(self.url, json=payload) as response:
                # 检查HTTP状态码，非200范围则抛出异常
                response.raise_for_status()
                # 解析JSON响应为字典
                result: dict[str, Any] = await response.json()
        except TimeoutError as exc:
            total_timeout = self.timeout.total if self.timeout else 0.0
            logger.error(f"Reranking request timeout after {total_timeout:.1f}s")
            raise exc
        except aiohttp.ClientError as exc:
            logger.error(f"Reranking request failed: {exc}")
            raise exc

        # 提取结果并按索引排序（确保顺序与输入一致）
        processed = sorted(self._extract_results(result), key=lambda item: item.get("index", 0))
        # 提取相关性分数并转为浮点数列表
        return [float(entry.get("relevance_score", 0.0)) for entry in processed]

    def compute_score(self, sentence_pairs, batch_size=256, max_length=512, normalize=False):
        """同步计算相关性分数的包装方法
        
        如果当前没有运行中的事件循环，则创建新的异步任务执行；
        如果已有事件循环在运行，则抛出异常，建议使用acompute_score
        
        Raises:
            RuntimeError: 当在已有事件循环中调用时抛出
        """
        try:
            _ = asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.acompute_score(sentence_pairs, batch_size, max_length, normalize))
        raise RuntimeError("compute_score cannot be used while an event loop is running. Use acompute_score instead.")

    async def test_connection(self) -> tuple[bool, str]:
        """测试与重排序服务的连接是否正常
        
        Returns:
            (是否成功, 状态消息) 元组
        """
        try:
            scores = await self._batch_rerank("test query", ["test document"], max_length=128)
            if scores:
                return True, "连接正常"
            return False, "响应无效"
        except Exception as e:
            error_msg = str(e)
            logger.error(f"Rerank connection test failed: {error_msg}")
            return False, error_msg
        finally:
            await self.aclose()

    async def aclose(self) -> None:
        """异步关闭aiohttp会话，释放资源"""
        # 检查会话是否存在且未关闭
        if self.session and not self.session.closed:
            await self.session.close()

    def __del__(self) -> None:
        """析构函数，确保会话被正确关闭，在对象被垃圾回收时执行
        
        处理不同的事件循环状态：
        - 无事件循环：使用asyncio.run
        - 循环已关闭：使用asyncio.run
        - 循环未运行：使用loop.run_until_complete
        - 循环正在运行：跳过（由事件循环管理）
        """
        # 检查会话是否存在且未关闭
        if self.session and not self.session.closed:
            try:
                # 尝试获取当前事件循环
                loop = asyncio.get_event_loop()
            except RuntimeError:
                # 没有事件循环
                # 使用asyncio.run运行异步关闭
                asyncio.run(self.aclose())
                return

            # 检查循环是否已关闭
            if loop.is_closed():
                # 循环已关闭，新建运行
                asyncio.run(self.aclose())
            elif not loop.is_running():
                # 检查循环是否未运行
                # 在当前循环中运行直到完成
                loop.run_until_complete(self.aclose())

class OpenAIReranker(BaseReranker):
    def _build_payload(self, query: str, documents: list[str], max_length: int) -> dict[str, Any]:
        return {
            "model": self.model,
            "query": query,
            "documents": documents,
            "max_chunks_per_doc": max_length,
        }

    def _extract_results(self, result: dict[str, Any]) -> list[dict[str, Any]]:
        return list(result.get("results", []))


class DashscopeReranker(BaseReranker):
    def _build_payload(self, query: str, documents: list[str], max_length: int) -> dict[str, Any]:
        params = {"top_n": len(documents), "return_documents": False}
        instruct = self.parameters.get("instruct")
        if instruct:
            params["instruct"] = instruct
        return {
            "model": self.model,
            "input": {"query": query, "documents": documents},
            "parameters": params,
        }

    def _extract_results(self, result: dict[str, Any]) -> list[dict[str, Any]]:
        return list(result.get("output", {}).get("results", []))

def build_reranker(info, **kwargs):
    if not info:
        raise ValueError("Unknown reranker model")
    if info.model_type != "rerank":
        raise ValueError(f"Model {info.spec} is not a rerank model (type={info.model_type})")
    if not info.api_key:
        raise ValueError(f"{info.display_name} api_key is required")

    parameters = dict(info.extra.get("parameters") or {})
    parameters.update(kwargs.pop("parameters", {}) or {})
    reranker_kwargs = {**kwargs, "parameters": parameters}
    protocol = info.extra.get("rerank_protocol") or info.extra.get("protocol")

    if protocol == "dashscope":
        return DashscopeReranker(
            model_name=info.model_id,
            api_key=info.api_key,
            base_url=info.base_url,
            **reranker_kwargs,
        )
    return OpenAIReranker(
        model_name=info.model_id,
        api_key=info.api_key,
        base_url=info.base_url,
        **reranker_kwargs,
    )


async def get_reranker(spec: str, **kwargs):
    info = await ModelProviderMapper.get_model_info(spec)
    if not info:
        raise ValueError(f"Unknown reranker model spec: {spec}")
    return build_reranker(info, **kwargs)

