# 不使用 `AuthPermission` 获取当前用户信息

## 结论

“不使用 auth”需要先区分两种含义：

1. **不做菜单/角色权限校验，但请求仍携带登录 Token**：使用 `Depends(get_current_user)`。这是本项目获取完整、可信当前用户信息的推荐方式。
2. **控制器和 Service 都不注入 `AuthSchema`**：可以从 `request.state.ctx.jwt_user_info` 读取中间件已解析的会话摘要，但它不是完整用户对象，也不能作为敏感操作的认证或授权依据。

如果请求没有 Token，且没有受信任的上游身份（例如 API 网关签名的用户头），服务端无法判断“当前用户”是谁；此时只能按匿名/系统任务处理，不能从请求参数或普通 Header 直接相信一个 `user_id`。

## 推荐：只认证，不做权限校验

`AuthPermission` 在认证后会检查菜单权限，并为下游 CRUD 设置数据权限开关。若接口只需要识别登录用户，不需要这些处理，直接依赖 `get_current_user`：

```python
from typing import Annotated

from fastapi import Depends

from app.core.base_schema import AuthSchema
from app.core.dependencies import get_current_user


@DemoRouter.post("/submit")
async def submit_controller(
    data: SubmitSchema,
    auth: Annotated[AuthSchema, Depends(get_current_user)],
):
    user = auth.get_user()
    assert user is not None  # get_current_user 成功后必定存在

    return await DemoService.submit(
        data=data,
        user_id=user.id,
        username=user.username,
        tenant_id=auth.tenant_id,
    )
```

这会执行以下校验：JWT 解析、Redis 在线会话检查、滑动续期、数据库用户存在及启用状态检查。它**不会**执行 `AuthPermission(["模块:资源:操作"])` 的菜单权限检查。

项目中现有的“当前用户”接口可作参考：`app/api/v1/module_system/user/controller.py` 的 `/current/info`。

### Service 层不想传递整个 `auth`

不要让 Service 自行读取全局请求对象；在 Controller 中提取业务真正需要的字段后传入，依赖更明确，也便于单测：

```python
class DemoService:
    @classmethod
    async def submit(cls, data: SubmitSchema, user_id: int, username: str, tenant_id: int | None):
        # 使用 user_id 记录归属或审计信息
        ...
```

若 CRUD 需要自动填充 `created_id`、`updated_id`、`tenant_id` 或执行租户/数据权限过滤，则仍应将完整 `AuthSchema` 传给 CRUD：

```python
result = await DemoCRUD(auth).create(data=data)
```

## 不注入 `AuthSchema` 时读取会话摘要

非白名单 API 的 `TenantMiddleware` 会尝试从 `Authorization: Bearer <access_token>` 中取 Token，使用 JWT 的 `sub` 查 Redis 会话，并把会话摘要写到 `request.state.ctx.jwt_user_info`。控制器可以这样读取：

```python
from fastapi import Request


@DemoRouter.get("/lightweight")
async def lightweight_controller(request: Request):
    ctx = getattr(request.state, "ctx", None)
    session = ctx.jwt_user_info if ctx else None

    if not session:
        # 该请求未携带可解析的登录会话，按匿名请求处理
        return {"user_id": None, "username": None}

    return {
        "user_id": session.get("user_id"),
        "username": session.get("user_name"),
        "tenant_id": session.get("tenant_id"),
        "is_superuser": session.get("is_superuser", False),
    }
```

当前 Redis 会话摘要由登录流程写入，包含以下常用字段：

| 字段 | 说明 |
| --- | --- |
| `session_id` | 当前登录会话 ID |
| `user_id` | 用户主键 ID |
| `user_name` | 登录账号 |
| `name` | 用户名称/昵称 |
| `tenant_id` | 当前租户 ID |
| `is_superuser` | 是否超级管理员 |
| `ipaddr`、`login_location` | 登录 IP 与登录地点 |
| `login_type` | 登录类型 |

### 此方式的限制

- `jwt_user_info` 是会话字典，不是 `UserModel`，没有 `roles`、`dept`、`positions` 等关联信息。
- 中间件会吞掉 Token 解析或 Redis 查询异常，并继续处理请求；因此该字段可能为空。
- `/docs`、`/openapi.json`、健康检查及配置的租户白名单路径会跳过该中间件，不能依赖此字段。
- 它不替代 `get_current_user`：不要用它来决定写入的审计人、租户隔离、权限放行、付款或其他敏感业务。

## 仅在任意位置获取当前租户 ID

若业务只关心租户，而代码不在 Controller 参数中，可以使用 ContextVar：

```python
from app.core.dependencies import get_current_tenant_id


tenant_id = await get_current_tenant_id()
```

该值由 `TenantMiddleware` 设置。未携带有效 Token、白名单路径或异步任务中都会得到 `None`。它只能提供租户上下文，不能提供用户 ID、用户名或完整用户信息。

## 无登录认证的接口和后台任务

### 公开接口

没有经过 `get_current_user` 的公开接口应视为匿名接口。若需要记录来源，可记录客户端 IP、请求 ID 等非用户身份字段；不要接受客户端提交的 `user_id` 作为当前用户。

### 内部服务/网关透传身份

若身份由 API 网关或上游服务提供，应先实现并使用一个专用依赖：验证网关签名、服务间凭证或 mTLS 后，再将已验证的 `user_id` 映射为本地用户。不能直接信任 `X-User-Id` 这类可由客户端伪造的 Header。

### 定时任务、消息消费等非 HTTP 场景

没有请求上下文，也就没有“当前登录用户”。需要明确传入操作者 ID，或创建表示系统操作者的 `AuthSchema` 后再调用依赖 CRUD 权限/审计字段的业务；不要把 `None` 默认为某个真实用户。

```python
# 示例：由任务配置明确给出系统操作者，而不是伪造当前登录用户
auth = AuthSchema(db=db, tenant_id=tenant_id, check_data_scope=False)
auth.user = system_user
await DemoCRUD(auth).create(data=data)
```

## 选择指南

| 场景 | 使用方式 |
| --- | --- |
| 已登录，只需识别用户，不校验菜单权限 | `Depends(get_current_user)` |
| 已登录，需要菜单权限校验 | `Depends(AuthPermission([...]))` |
| 只做非敏感展示/日志补充，且不想注入 `AuthSchema` | `request.state.ctx.jwt_user_info`，并接受其可能为空 |
| 只需要当前租户 | `await get_current_tenant_id()` |
| 无 Token 的公开接口或后台任务 | 不存在当前登录用户；显式传入经过验证的操作者或按系统任务处理 |
