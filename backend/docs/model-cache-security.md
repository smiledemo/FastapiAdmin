# 模型配置 Redis 缓存的密钥安全说明与方案

## 那段提示是什么意思

模型供应商的 `api_key` 是调用 OpenAI、Anthropic 等外部服务的凭证。持有该值的人可以
在对应供应商账户下发起请求、产生费用，甚至访问该密钥可访问的资源。因此它不应出现在
任何“普通缓存数据”或管理页面中。

如果把完整模型配置直接写入 Redis：

```json
{
  "model_id": "gpt-4o-mini",
  "api_key": "sk-真实密钥"
}
```

那么以下位置都可能泄露密钥：

1. Redis 服务器、备份文件、AOF/RDB 持久化文件和日志；
2. 拥有 Redis 读取权限的运维脚本或其他服务；
3. 本项目的“缓存监控”接口。该接口可以按缓存 key 读取并返回 value；
4. 因错误记录、调试输出或内存转储而留下的缓存值。

所以“Redis 设置访问权限”是指缩小谁能读 Redis；“禁止缓存监控展示 value”是指即使后台
管理员可看缓存，也不让接口把 `api_key` 原文返回；“只缓存配置、从数据库读取 api_key”
是指不要将密钥写入 Redis。

## 推荐方案：Redis 仅缓存可公开配置，API Key 留在数据库

这是最适合当前项目的平衡方案：Redis 加速模型定位和非敏感配置读取；数据库仍是 API Key
的唯一存储位置。调用模型时多一次按主键查询数据库，但避免了密钥进入缓存、缓存监控和
Redis 备份。

缓存 JSON 不包含 `api_key`，只保存能定位数据库记录和创建客户端的非敏感配置：

```json
{
  "provider_id": "openai",
  "model_id": "gpt-4o-mini",
  "model_type": "chat",
  "provider_type": "openai",
  "base_url": "https://api.openai.com/v1",
  "request_body_overrides": {}
}
```

其中 `provider_id` / `model_id` 用于从数据库查询供应商的 `api_key`。

### 数据流

```text
模型加载
  │
  ├─ Redis: model_cache.get(spec)
  │      └─ 取得模型类型、URL、供应商标识（无密钥）
  │
  └─ 数据库: 按 provider_id 查询 ModelProviderModel
         └─ 取得 api_key（不写入 Redis、不返回给前端）
```

### 1. `model_cache` 的缓存内容

`app/agent/model_cache.py` 的 `set()` 调用只传入以下字段；**不要**传 `api_key`：

```python
await model_cache.set(
    f"{provider.provider_id}:{model.model_id}",
    {
        "provider_id": provider.provider_id,
        "model_id": model.model_id,
        "model_type": model.model_type,
        "provider_type": provider.provider_type or "openai",
        "base_url": model.base_url_override or provider.base_url,
        "request_body_overrides": {},
    },
)
```

### 2. 为加载模型建立一个“只读密钥查询”函数

可在 `app/agent/model_cache.py` 或单独的 `app/agent/model_config.py` 中实现。以下例子按当前
模型表结构查询：`ModelsManagerModel.model_provider_id` 对应
`ModelProviderModel.provider_id`。

```python
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.plugin.module_model_provider.model_provider.model import ModelProviderModel


async def get_provider_api_key(db: AsyncSession, provider_id: str) -> str:
    result = await db.execute(
        select(ModelProviderModel.api_key).where(
            ModelProviderModel.provider_id == provider_id,
            ModelProviderModel.is_enabled.is_(True),
        )
    )
    api_key = result.scalar_one_or_none()
    if not api_key:
        raise ValueError(f"模型供应商 '{provider_id}' 未配置 API Key 或已停用")
    return api_key
```

注意：若模型数据按租户隔离，查询必须增加当前 `tenant_id` 条件，不能只按
`provider_id` 查询。例如：

```python
ModelProviderModel.tenant_id == tenant_id
```

### 3. `load_chat_model` 使用缓存配置 + 数据库密钥

由于数据库会话也是异步资源，调用方应传入已有的 `AsyncSession`（通常来自 FastAPI
依赖注入中的 `auth.db`），而不是在底层函数中创建一个新会话：

```python
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.model_cache import model_cache
from app.agent.model_config import get_provider_api_key


async def load_chat_model(
    fully_specified_name: str | None,
    *,
    db: AsyncSession,
    **kwargs,
) -> BaseChatModel:
    if not fully_specified_name:
        raise ValueError("模型 spec 不能为空")

    info = await model_cache.get(fully_specified_name)
    if not info:
        raise ValueError(f"Unknown model spec: '{fully_specified_name}'")
    if info["model_type"] != "chat":
        raise ValueError(f"Model {fully_specified_name} is not a chat model")

    api_key = await get_provider_api_key(db, info["provider_id"])
    # 之后创建 ChatOpenAI / ChatAnthropic 时传入 api_key；不要将其记录到日志。
```

若当前调用链已有 `auth: AuthSchema`，可以把 `db=auth.db` 传入。`auth.db` 为 `None` 时应在
调用前报错，而不是静默创建不受请求事务管理的数据库会话。

## 性能改进：数据库查询很频繁怎么办？

先采用推荐方案并观察数据库负载。模型调用通常远比一次按索引读取供应商记录耗时；多数
场景中这次查询不是瓶颈。

若确实需要减少读取，可使用**进程内短 TTL 缓存**保存 API Key，而不是 Redis：

```python
import time

_key_cache: dict[str, tuple[float, str]] = {}
_KEY_TTL_SECONDS = 60


async def get_provider_api_key_cached(db: AsyncSession, provider_id: str) -> str:
    cached = _key_cache.get(provider_id)
    now = time.monotonic()
    if cached and now - cached[0] < _KEY_TTL_SECONDS:
        return cached[1]

    api_key = await get_provider_api_key(db, provider_id)
    _key_cache[provider_id] = (now, api_key)
    return api_key


def invalidate_provider_api_key(provider_id: str) -> None:
    _key_cache.pop(provider_id, None)
```

供应商的 API Key 更新、禁用或删除后调用 `invalidate_provider_api_key(provider_id)`。
这个缓存只存在于当前 Python 进程内存、最多 60 秒；它不会进入 Redis、Redis 备份或缓存
监控接口。多 worker 部署时每个 worker 各有一份，更新后最多会使用旧密钥一个 TTL 周期。

## 必须保留完整配置在 Redis 时的补救措施

不推荐，但如果为了性能或架构必须把 `api_key` 放 Redis，应同时完成以下所有措施。

### A. 缓存监控接口禁止读取模型缓存 value

当前缓存监控服务会直接读取指定 key 的 value。至少在
`app/api/v1/module_monitor/cache/service.py` 的读取逻辑中拒绝该前缀：

```python
MODEL_CACHE_PREFIX = "model_info"

# get_monitor_cache_value() 的开头
if cache_name == MODEL_CACHE_PREFIX:
    raise CustomException(msg="模型配置缓存包含敏感信息，禁止查看缓存内容")
```

也应从“可监控缓存名称”的列表中排除该前缀，或只显示名称和 key 数量，不显示 value。
注意：这只能保护本项目的 HTTP 接口，不能保护直接登录 Redis 的人。

### B. Redis ACL：为应用创建最小权限账号

不要让应用使用 Redis 默认用户，生产环境也不要暴露 Redis 端口到公网。可用 Redis ACL
创建只能访问指定 key 前缀、只允许应用所需命令的用户。

示例（需在 Redis 管理终端执行，并将密码替换为由密码管理器生成的强随机值）：

```redis
ACL SETUSER fastapi-admin on >替换为强随机密码 ~model_info:* ~system_config:* ~tenant_config:* ~user_session:* ~access_token:* ~refresh_token:* ~captcha_codes:* ~fastapi-admin-cache:* +get +set +del +exists +ttl +expire +mget +keys +scan +ping +info +eval
ACL SAVE
```

这只是示例：项目还使用限流器、调度器及其他模块，实际允许的 key 模式和命令需通过测试后
补全。`KEYS`、`INFO` 等命令权限也应按真实需要尽量收紧。应用配置中使用独立账号：

```env
REDIS_USER=fastapi-admin
REDIS_PASSWORD=替换为强随机密码
```

### C. Redis 网络和传输保护

1. Redis 绑定内网地址，安全组/防火墙只放行应用服务器；不向公网开放 `6379`。
2. 跨主机或跨网络部署时使用 TLS（`rediss://`），避免 API Key 在网络中明文传输。
3. 给 Redis 配置备份、快照和日志设置同等级访问控制与加密。
4. 不在日志、异常消息、监控指标、前端接口中输出整个模型配置对象。

## 选择建议

| 方案 | Redis 有 API Key | 性能 | 推荐程度 |
| --- | --- | --- | --- |
| Redis 缓存非敏感配置 + DB 读取密钥 | 否 | 高（多一次索引查询） | 推荐 |
| 上述方案 + 进程内 60 秒密钥缓存 | 否 | 很高 | 高并发时推荐 |
| 完整配置放 Redis + ACL/脱敏/TLS | 是 | 很高 | 仅确有必要时 |

无论选择哪一种，都不要把 API Key 返回给前端；创建/更新供应商后端接口的响应 Schema 也应使用
掩码值（如 `sk-...abcd`）或完全省略 `api_key`。
