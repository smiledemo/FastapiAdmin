# 项目中的 Redis 操作指南

本文说明如何在本项目的后端中使用已有的异步 Redis 客户端执行增、删、改、查、设置过期时间、批量操作、Hash 和分布式锁。示例均可放入现有 `async` Controller 或 Service 方法；不需要新建 Redis 连接。

## 取得 Redis 客户端

项目启动时只创建一个 `redis.asyncio.Redis` 实例，并保存到 `app.state.redis`。下面两种方式
使用的都是这一个连接池；不要在业务代码中调用 `Redis.from_url()`，也不要使用同步 Redis
客户端。

### 1. Controller 通过 `Depends` 获取，再传给 Service

这是项目现有 Controller 最常见的写法。`redis_getter` 从 `app.state.redis` 取出客户端，
FastAPI 将它注入 Controller 参数；Controller 再把它传给 Service。

```python
# controller.py
from typing import Annotated

from fastapi import Depends
from redis.asyncio.client import Redis

from app.core.dependencies import redis_getter


@router.post("/refresh/{user_id}")
async def refresh_controller(
    user_id: int,
    redis: Annotated[Redis, Depends(redis_getter)],
):
    await ProfileService.refresh(redis, user_id)
```

```python
# service.py
from redis.asyncio.client import Redis

from app.core.redis_crud import RedisCURD


class ProfileService:
    @staticmethod
    async def refresh(redis: Redis, user_id: int) -> None:
        cache = RedisCURD(redis)
        await cache.set(f"my_feature:profile:{user_id}", {"ready": True}, expire=300)
```

适用于只由 HTTP / WebSocket Controller 调用的 Service。优点是依赖关系清楚、测试时可以
方便地传入 mock Redis。

### 2. Service 内部直接使用 Redis

适用于 Service 会被 Controller、定时任务、消息消费者等多处调用的场景。只在应用启动时
注入一次 Redis；之后 Service 的业务方法不再接收 `redis` 参数。

#### 2.1 初始化

先在业务 Service 中保留 Redis 客户端。`_cache()` 使用项目的 `RedisCURD` 封装，`_client()`
用于 `SET NX`、Hash、`SCAN` 等原始 redis-py 命令。

```python
# service.py
from redis.asyncio.client import Redis

from app.core.redis_crud import RedisCURD


class ProfileService:
    _redis: Redis | None = None

    @classmethod
    async def init_redis(cls, redis: Redis) -> None:
        cls._redis = redis

    @classmethod
    def _client(cls) -> Redis:
        if cls._redis is None:
            raise RuntimeError("ProfileService 尚未初始化 Redis")
        return cls._redis

    @classmethod
    def _cache(cls) -> RedisCURD:
        return RedisCURD(cls._client())
```

然后在 `app/init_app.py` 的 `lifespan()` 中初始化一次：

```python
# 导入实际业务的 ProfileService
await ProfileService.init_redis(app.state.redis)
```

`app.state.redis` 已由项目启动流程创建，并在关闭阶段统一释放；Service 不应自行调用
`close()`，也不要在模块导入时调用 `Redis.from_url()` 新建连接。

#### 2.2 直接使用

初始化完成后，在 Controller、定时任务或其他 Service 中，直接调用业务方法：

```python
await ProfileService.save(user_id, {"id": user_id, "name": "Alice"})
profile = await ProfileService.get(user_id)
await ProfileService.delete(user_id)
```

整个调用链中都不需要 `redis: Annotated[Redis, Depends(redis_getter)]`，也不需要传递
`redis` 参数。

#### 2.3 常用方法

将以下方法添加到同一个 `ProfileService`。键名前缀请替换为你的业务前缀。

```python
import json


class ProfileService:
    # 保留 2.1 中的 _redis、init_redis、_client、_cache

    @classmethod
    async def save(cls, user_id: int, profile: dict) -> bool:
        """写入 JSON，过期时间为 1 小时。"""
        return await cls._cache().set(
            f"my_feature:profile:{user_id}", profile, expire=3600
        )

    @classmethod
    async def get(cls, user_id: int) -> dict | None:
        raw = await cls._cache().get(f"my_feature:profile:{user_id}")
        return json.loads(raw) if raw is not None else None

    @classmethod
    async def delete(cls, user_id: int) -> bool:
        return await cls._cache().delete(f"my_feature:profile:{user_id}")

    @classmethod
    async def exists(cls, user_id: int) -> bool:
        return bool(await cls._cache().exists(f"my_feature:profile:{user_id}"))

    @classmethod
    async def refresh_ttl(cls, user_id: int) -> bool:
        return await cls._cache().expire(f"my_feature:profile:{user_id}", expire=600)

    @classmethod
    async def ttl(cls, user_id: int) -> int:
        return await cls._cache().ttl(f"my_feature:profile:{user_id}")

    @classmethod
    async def get_many(cls, user_ids: list[int]) -> list:
        keys = [f"my_feature:profile:{user_id}" for user_id in user_ids]
        return await cls._cache().mget(keys)

    @classmethod
    async def delete_all(cls) -> None:
        """大批量删除使用 SCAN，避免 KEYS 阻塞 Redis。"""
        client = cls._client()
        keys = [key async for key in client.scan_iter(match="my_feature:profile:*")]
        if keys:
            await client.delete(*keys)

    @classmethod
    async def create_once(cls, token: str) -> bool:
        """NX 原子创建：键已存在时返回 False。"""
        return bool(await cls._client().set(
            name=f"my_feature:once:{token}", value="1", ex=300, nx=True
        ))

    @classmethod
    async def set_level(cls, user_id: int, level: str) -> None:
        key = f"my_feature:user:{user_id}"
        await cls._client().hset(key, "level", level)
        await cls._client().expire(key, 3600)

    @classmethod
    async def get_level(cls, user_id: int) -> str | None:
        return await cls._client().hget(f"my_feature:user:{user_id}", "level")
```

`ttl()` 返回剩余秒数，`-1` 表示永久键，`-2` 表示键不存在；`get_many()` 的返回结果顺序与
传入的 `user_ids` 一致，缺失项为 `None`。分布式锁的写法见下文“分布式锁”章节。

## 键名与数据格式

新增业务键请用稳定且明确的前缀，例如：

```python
key = f"my_feature:profile:{user_id}"
```

避免使用项目已有前缀：`access_token:`、`refresh_token:`、`user_session:`、`captcha_codes:`、`system_config:`、`system_dict:`、`tenant_config:`、`fastapiadmin:request_limiter:`、`fastapi-admin-cache:`。

`RedisCURD.set()` 会将字符串、整数、浮点数直接转为字符串；字典、列表等会自动 `json.dumps()`。读取 JSON 后需自行反序列化：

```python
import json

profile = {"id": user_id, "name": "Alice", "tags": ["vip"]}
await cache.set(key, profile, expire=3600)

raw = await cache.get(key)
profile = json.loads(raw) if raw is not None else None
```

Pydantic 数据应先转换为 JSON 兼容格式：

```python
await cache.set(key, schema.model_dump(mode="json"), expire=3600)
```

## 字符串 KV：增、查、改、删

Redis 的“新增”和“修改”都用 `SET`：键不存在时创建，存在时覆盖。

```python
# 新增，保存 1 小时
created = await cache.set("my_feature:counter:1", 1, expire=3600)

# 查询；不存在或调用失败时返回 None
value = await cache.get("my_feature:counter:1")

# 修改：覆盖旧值，并重置 TTL 为 30 分钟
updated = await cache.set("my_feature:counter:1", 2, expire=1800)

# 删除一个或多个键
deleted = await cache.delete("my_feature:counter:1", "my_feature:counter:2")
```

`set()`、`delete()` 返回 `bool`。项目连接已启用 `decode_responses=True`，正常读取结果是 `str`，不是 `bytes`。

如需仅在键不存在时创建，使用原始客户端的原子 `SET NX`：

```python
created = await redis.set(
    name="my_feature:once:abc", value="value", ex=300, nx=True,
)
if not created:
    # 键已经被其他请求创建
    ...
```

## 过期时间（TTL）

TTL 的单位为秒。优先在写入时设置，避免留下永久键：

```python
# 写入时设置 TTL（推荐）
await cache.set("my_feature:code:abc", "123456", expire=60)

# 修改已有键的 TTL
ok = await cache.expire("my_feature:code:abc", expire=120)

# 查询剩余 TTL
seconds = await cache.ttl("my_feature:code:abc")
```

| `ttl()` 返回值 | 含义 |
| --- | --- |
| `>= 0` | 剩余秒数 |
| `-1` | 键存在但未设置 TTL |
| `-2` | 键不存在（Redis 原始语义） |

`RedisCURD.ttl()` 遇到异常也返回 `-1`；如果业务要严格区分异常和永久键，可再调用 `exists()` 或记录日志。

永久保存时明确传 `expire=None`：

```python
await cache.set("my_feature:settings:1", {"enabled": True}, expire=None)
```

移除已有 TTL（变为永久键）目前未封装，可直接调用：

```python
await redis.persist("my_feature:settings:1")
```

## 判断存在、批量读取与批量删除

```python
# 单键是否存在；返回 Redis 计数，可在单键场景作为布尔值使用
exists = await cache.exists("my_feature:profile:1")

# 批量读取，返回顺序与 keys 一致，缺失项为 None
keys = ["my_feature:profile:1", "my_feature:profile:2"]
values = await cache.mget(keys)

# 获取匹配键、删除匹配键：仅适合较小键空间
keys = await cache.get_keys("my_feature:profile:*")
await cache.clear("my_feature:profile:*")
```

`get_keys()` 与 `clear()` 内部使用 Redis `KEYS`，大量键时可能阻塞 Redis。线上大批量操作应使用 `SCAN`：

```python
keys = [key async for key in redis.scan_iter(match="my_feature:profile:*")]
if keys:
    await redis.delete(*keys)
```

不要调用 `cache.clear()` 的默认参数；默认模式为 `*`，会删除当前逻辑库内所有键，包括登录会话和限流数据。

## Hash 操作

Hash 适合保存一组相关的简单字段：

```python
# 新增或更新字段；复杂值先 json.dumps()
await cache.hash_set("my_feature:user:1", "name", "Alice")
await cache.hash_set("my_feature:user:1", "level", "vip")

# 批量读取字段，结果顺序与字段列表一致
name, level = await cache.hash_get("my_feature:user:1", ["name", "level"])
```

当前封装只提供 `HSET` 与 `HMGET`。完整查询、删除字段及设置整个 Hash 的 TTL 可直接用原始客户端：

```python
data = await redis.hgetall("my_feature:user:1")
await redis.hdel("my_feature:user:1", "level")
await redis.expire("my_feature:user:1", 3600)  # TTL 作用于整个 Hash
```

## 分布式锁：防止并发重复处理

多实例或并发请求可能重复执行同一项昂贵业务时，可使用锁。必须设置 TTL，并使用带锁值校验的 `unlock()` 释放：

```python
lock_key = f"my_feature:lock:report:{report_id}"
locked, lock_value = await cache.lock(lock_key, expire=30)
if not locked:
    # 已有其他实例正在处理
    ...

try:
    # 仅锁持有者执行的业务
    ...
finally:
    await cache.unlock(lock_key, lock_value)
```

任务可能超时则由持有者续约：

```python
renewed = await cache.renew_lock(lock_key, expire=30, value=lock_value)
```

不要在分布式锁场景使用 `unlock_simple()`；它不校验锁值，旧实例可能误删其他实例刚获取的新锁。

## 缓存整个接口响应（可选）

如果需求是缓存完整的只读接口响应，而非手动保存业务数据，使用已有装饰器；写接口后清理对应 namespace：

```python
from app.core import cache_util
from app.core.cache_util import cache

@router.get("/list")
@cache(expire=300, namespace="my_feature_list")
async def get_list():
    return {"items": []}

@router.post("/item")
async def create_item():
    # 写库成功后，立即让列表缓存失效
    await cache_util.clear(namespace="my_feature_list")
    return {"ok": True}
```

## 快速选择

| 场景 | 推荐方式 |
| --- | --- |
| 单值或 JSON 缓存 | `RedisCURD.set/get/delete` |
| 更新数据 | `set()` 覆盖；JSON 则读出、修改、再写回 |
| 设置 TTL | `set(..., expire=秒数)`；已有键用 `expire()` |
| 多字段对象 | `hash_set/hash_get`；其他 Hash 命令用 `redis` |
| 并发防重 | `lock/unlock`，在 `finally` 释放 |
| 大批量清理 | `scan_iter`，不要用 `KEYS` |
| 整个 HTTP 响应 | `@cache`，写后 `cache_util.clear(namespace=...)` |

所有 Redis 操作都是异步的，必须加 `await`。`RedisCURD` 多数方法在 Redis 异常时会记录日志并返回默认值；一次性令牌、锁等必须成功的场景，应检查返回值后按业务需要报错或降级。

相关实现：`app/core/redis_crud.py`、`app/core/dependencies.py`、`app/core/cache_util.py`。
