"""模型入口统一查库的回归测试。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.models import chat, embed, rerank


def model_info(model_type: str):
    return SimpleNamespace(
        provider_id="example",
        provider_type="openai",
        model_id="sample",
        model_type=model_type,
        spec="example:sample",
        display_name="Sample",
        api_key="test-key",
        base_url="https://example.test/v1",
        request_body_overrides={},
        extra={},
        dimension=3,
        batch_size=2,
    )


@pytest.mark.asyncio
async def test_chat_load_and_select_query_database(monkeypatch):
    info = model_info("chat")
    get_info = AsyncMock(return_value=info)
    monkeypatch.setattr(chat.ModelProviderMapper, "get_model_info", get_info)
    client = object()
    monkeypatch.setattr(chat, "build_chat_model", lambda *args, **kwargs: client)

    assert await chat.load_chat_model(info.spec) is client
    selected = await chat.select_model(info.spec, model_params={"temperature": 0.2})
    assert selected.model is client
    assert selected.model_name == info.model_id
    assert get_info.await_count == 2


@pytest.mark.asyncio
async def test_embedding_and_rerank_query_database(monkeypatch):
    embedding = model_info("embedding")
    get_info = AsyncMock(return_value=embedding)
    monkeypatch.setattr(embed.ModelProviderMapper, "get_model_info", get_info)

    client = await embed.select_embedding_model(embedding.spec)
    assert client.model == embedding.model_id
    assert client.batch_size == embedding.batch_size
    details = await embed.get_embedding_model_info_by_id(embedding.spec)
    assert details["dimension"] == embedding.dimension
    assert get_info.await_count == 2

    ranking = model_info("rerank")
    get_rerank_info = AsyncMock(return_value=ranking)
    monkeypatch.setattr(rerank.ModelProviderMapper, "get_model_info", get_rerank_info)
    ranker = await rerank.get_reranker(ranking.spec)
    assert isinstance(ranker, rerank.OpenAIReranker)
    assert ranker.model == ranking.model_id
    get_rerank_info.assert_awaited_once_with(ranking.spec)


@pytest.mark.asyncio
async def test_wrong_model_type_is_rejected(monkeypatch):
    info = model_info("embedding")
    monkeypatch.setattr(chat.ModelProviderMapper, "get_model_info", AsyncMock(return_value=info))
    with pytest.raises(ValueError, match="not a chat model"):
        await chat.load_chat_model(info.spec)
