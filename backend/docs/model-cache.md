# 模型配置 Redis 缓存：`model_cache.get()` 实现

目标：业务代码只需要调用：

```python
info = await model_cache.get("openai:gpt-4o-mini")
```

不需要传递 Redis 实例，也不需要重复写 `RedisCURD(redis)`。本方案沿用项目
`app.core.cache_util` 的初始化模式：应用启动时注入一次 Redis，模块级单例随后直接使用。

## 1. 新建缓存封装

新建 `app/agent/model_cache.py`：

```python
import json
from typing import Any

from redis.asyncio.client import Redis

from app.core import logger
from app.core.redis_crud import RedisCURD


class ModelCache:
    """模型配置缓存。应用启动时调用一次 init()，业务侧使用 get()。"""

    PREFIX = "model_info"

    def __init__(self) -> None:
        self._redis: Redis | None = None

    async def init(self, redis: Redis) -> None:
        """由 FastAPI lifespan 调用一次，保存项目 Redis 连接。"""
        self._redis = redis

    @property
    def _crud(self) -> RedisCURD:
        if self._redis is None:
            raise RuntimeError("ModelCache 尚未初始化；请确认 lifespan 中已调用 model_cache.init()")
        return RedisCURD(self._redis)

    def _key(self, spec: str) -> str:
        if not spec or ":" not in spec:
            raise ValueError("模型 spec 格式应为 '<provider_id>:<model_id>'")
        return f"{self.PREFIX}:{spec}"

    async def get(self, spec: str) -> dict[str, Any] | None:
        """按模型 spec 读取 JSON 配置；不存在时返回 None。"""
        raw = await self._crud.get(self._key(spec))
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            logger.warning(f"模型缓存 JSON 无效，已忽略: {self._key(spec)}")
            return None

    async def set(self, spec: str, info: dict[str, Any]) -> bool:
        """写入模型配置；expire=None 表示配置缓存不自动过期。"""
        return await self._crud.set(self._key(spec), info, expire=None)

    async def delete(self, spec: str) -> None:
        """删除一个模型配置。"""
        await self._crud.delete(self._key(spec))

    async def get_all_specs(self, model_type: str | None = None) -> list[str]:
        """列出缓存中的 spec；model_type 传入时只返回对应类型。"""
        keys = await self._crud.get_keys(f"{self.PREFIX}:*")
        specs: list[str] = []
        for key in keys:
            spec = key.removeprefix(f"{self.PREFIX}:")
            if model_type is None:
                specs.append(spec)
                continue
            info = await self.get(spec)
            if info and info.get("model_type") == model_type:
                specs.append(spec)
        return specs


model_cache = ModelCache()
```

## 2. 应用启动时初始化一次

在 `app/init_app.py` 的 `lifespan()` 中，和现有 `cache_util.init(...)` 放在一起：

```python
from app.agent.model_cache import model_cache

# ...
await model_cache.init(redis=app.state.redis)
logger.info("✅ 模型配置缓存初始化完成")
```

`app.state.redis` 只在这里出现一次；其余代码不接触 Redis 客户端。

## 3. 在 `load_chat_model` 中使用

`app/agent/models.py` 只需要导入并调用 `model_cache.get()`：

```python
from app.agent.model_cache import model_cache


async def load_chat_model(fully_specified_name: str | None, **kwargs) -> BaseChatModel:
    if not fully_specified_name:
        raise ValueError("模型 spec 不能为空")

    info = await model_cache.get(fully_specified_name)
    if not info:
        available_specs = await model_cache.get_all_specs("chat")
        raise ValueError(
            f"Unknown model spec: '{fully_specified_name}'. "
            f"Available chat models ({len(available_specs)}): {available_specs[:10]}"
        )

    if info["model_type"] != "chat":
        raise ValueError(
            f"Model {fully_specified_name} is not a chat model "
            f"(type={info['model_type']})"
        )

    # 后续直接使用字典字段：info["model_id"]、info["api_key"] 等。
```

虽无需传 `redis`，但 `get()` 仍要 `await`，因为 Redis 客户端是项目正在使用的
异步 `redis.asyncio`。

## 4. 模型管理增删改时同步缓存

缓存不能自行从数据库产生。模型供应商/模型配置保存成功后，组装完整配置并写入：

```python
spec = f"{provider.provider_id}:{model.model_id}"
await model_cache.set(
    spec,
    {
        "model_id": model.model_id,
        "model_type": model.model_type,
        "provider_type": provider.provider_type or "openai",
        "api_key": provider.api_key,
        "base_url": model.base_url_override or provider.base_url,
        # 需要额外请求体时才加入：
        "request_body_overrides": {},
    },
)
```

删除模型时：

```python
await model_cache.delete(f"{provider_id}:{model_id}")
```

若修改供应商的 `api_key`、`base_url` 或 `provider_type`，应遍历该供应商的模型并
重新 `set()`，避免旧配置继续被使用。

## 5. Redis 中的数据示例

```text
key: model_info:openai:gpt-4o-mini
value: {
  "model_id": "gpt-4o-mini",
  "model_type": "chat",
  "provider_type": "openai",
  "api_key": "sk-***",
  "base_url": "https://api.openai.com/v1",
  "request_body_overrides": {}
}
```

建议 Redis 设置访问权限、禁止在缓存监控接口展示此 key 的 value，或改为只缓存配置
并从受保护的数据库读取 `api_key`；当前示例为了满足模型加载需要，缓存内容含有密钥。
