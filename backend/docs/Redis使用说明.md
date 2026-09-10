# 项目中的 Redis 操作指南

本文说明如何在本项目的后端中使用已有的异步 Redis 客户端执行增、删、改、查、设置过期时间、批量操作、Hash 和分布式锁。示例均可放入现有 `async` Controller 或 Service 方法；不需要新建 Redis 连接。

## 取得 Redis 客户端

项目启动时创建一个 `redis.asyncio.Redis` 实例，保存至 `app.state.redis`。接口中使用依赖注入取得它：

```python
from typing import Annotated
from fastapi import APIRouter, Depends
from redis.asyncio.client import Redis

from app.core.dependencies import redis_getter
from app.core.redis_crud import RedisCURD

router = APIRouter()

@router.get("/example")
async def example(redis: Annotated[Redis, Depends(redis_getter)]):
    cache = RedisCURD(redis)
    ...
```

Service 方法则将 `redis: Redis` 作为参数由 Controller 传入。不要在每个请求中执行 `Redis.from_url()`，也不要使用同步 Redis 客户端。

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
