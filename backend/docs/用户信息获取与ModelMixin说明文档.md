# Service 层获取当前用户信息 & ModelMixin 值设置机制 说明文档

---

## 一、Service 层如何获取当前用户信息

### 1. 整体流转链路

```
HTTP Request
  → TenantMiddleware（中间件解析JWT，缓存会话信息到 request.state.ctx）
  → Controller（FastAPI Depends 注入 AuthPermission）
  → AuthPermission.__call__（依赖 get_current_user）
  → get_current_user（解码JWT → Redis查会话 → DB加载UserModel → 组装AuthSchema）
  → Controller 将 auth 传给 Service
  → Service 通过 auth 参数访问用户信息
```

### 2. Controller 层入口

文件：`controller.py`

每个接口方法通过 FastAPI 的 `Depends(AuthPermission(...))` 注入 `AuthSchema`，然后将其传递给 Service：

```python
@KnowledgeBasesRouter.post("/create")
async def create_knowledge_bases_controller(
    data: KnowledgeBasesCreateSchema,
    auth: AuthSchema = Depends(AuthPermission(["module_knowledge_bases:knowledge_bases:create"]))
) -> JSONResponse:
    result_dict = await KnowledgeBasesService.create_knowledge_bases_service(auth=auth, data=data)
    ...
```

### 3. AuthPermission 依赖注入机制

文件：`app/core/dependencies.py`

`AuthPermission` 是一个可调用类，其 `__call__` 方法依赖 `get_current_user`：

```python
class AuthPermission:
    async def __call__(self, auth: AuthSchema = Depends(get_current_user)) -> AuthSchema:
        # 1. 用 model_copy 派生带正确 check_data_scope 的实例
        # 2. 超管直接通过
        # 3. 普通用户检查角色权限
        # 4. 租户用户受套餐菜单约束
        return auth
```

### 4. get_current_user 核心流程

文件：`app/core/dependencies.py`

```python
async def get_current_user(request, db, redis, token) -> AuthSchema:
    # 1. 解码 JWT token → session_id
    # 2. 优先从 request.state.ctx（TenantMiddleware 缓存）读取会话信息
    # 3. 降级路径：从 Redis 读取完整会话信息
    # 4. Redis 在线检查 + 滑动续期
    # 5. 从独立只读会话加载 UserModel（含角色、菜单、部门、职位全量预加载）
    # 6. 设置 request.state.ctx（RequestContext）
    # 7. 组装 AuthSchema 并赋值 auth.user = user
    return auth
```

最终返回的 `AuthSchema` 包含：
- `auth.user` → `UserModel` ORM 实例（全量预加载，含 roles、menus、dept、positions）
- `auth.db` → 请求级事务数据库会话
- `auth.tenant_id` → 当前租户ID
- `auth.check_data_scope` → 是否检查数据权限

### 5. Service 层如何使用用户信息

文件：`service.py`

Service 的每个方法都以 `auth: AuthSchema` 作为第一个参数，通过以下方式获取用户信息：

#### 方式一：直接访问 auth.user（无类型补全）

```python
user_id = auth.user.id
username = auth.user.username
tenant_id = auth.user.tenant_id
is_superuser = auth.user.is_superuser
```

#### 方式二：使用 auth.get_user()（有 IDE 类型推断）

```python
user = auth.get_user()  # 返回 UserModel | None，有完整类型提示
if user:
    user_id = user.id
    username = user.username
```

#### 方式三：通过 CRUD 层间接使用

Service 将 `auth` 传递给 CRUD，CRUD 在 `CRUDBase` 中自动使用 `auth.user` 来：
- 填充审计字段（created_id, updated_id, deleted_id）
- 填充租户字段（tenant_id）
- 租户权限检查
- 数据权限过滤

```python
# Service 层
obj = await KnowledgeBasesCRUD(auth).create_knowledge_bases_crud(data=data)

# CRUD 层内部（CRUDBase.create）
if self.auth and self.auth.user:
    setattr(obj, "tenant_id", self.auth.tenant_id or self.auth.user.tenant_id)
    setattr(obj, "created_id", self.auth.user.id)
    setattr(obj, "updated_id", self.auth.user.id)
```

### 6. UserModel 可用属性一览

文件：`app/api/v1/module_system/user/model.py`

#### 6.1 UserModel 自有字段

| 属性 | 类型 | 说明 |
|------|------|------|
| `id` | int | 用户主键ID（来自ModelMixin，自增） |
| `uuid` | str | UUID全局唯一标识（来自ModelMixin，自动生成） |
| `username` | str | 登录账号 |
| `password` | str | 密码哈希值（敏感信息，业务层慎用） |
| `name` | str | 昵称/姓名 |
| `mobile` | str \| None | 手机号 |
| `email` | str \| None | 邮箱 |
| `avatar` | str \| None | 头像URL |
| `gender` | str \| None | 性别（0:男 1:女 2:未知），默认"2" |
| `is_superuser` | bool | 是否超管，默认False |
| `status` | int | 状态(0:启用 1:停用)，默认0 |
| `description` | str \| None | 备注/描述 |
| `tenant_id` | int | 所属租户ID（来自TenantMixin），默认1 |
| `dept_id` | int \| None | 所属部门ID（外键 -> sys_dept.id） |
| `last_login` | datetime \| None | 最后登录时间 |
| `gitee_login` | str \| None | Gitee OAuth 登录标识 |
| `github_login` | str \| None | Github OAuth 登录标识 |
| `wx_login` | str \| None | 微信 OAuth 登录标识 |
| `qq_login` | str \| None | QQ OAuth 登录标识 |

#### 6.2 UserModel 从 Mixin 继承的审计字段

| 属性 | 类型 | 说明 | 来源 |
|------|------|------|------|
| `is_deleted` | bool | 软删除标记(0:未删除) | ModelMixin |
| `created_time` | datetime | 创建时间 | ModelMixin |
| `updated_time` | datetime | 更新时间 | ModelMixin |
| `deleted_time` | datetime \| None | 删除时间 | ModelMixin |
| `created_id` | int \| None | 创建人ID | UserMixin |
| `updated_id` | int \| None | 更新人ID | UserMixin |
| `deleted_id` | int \| None | 删除人ID | UserMixin |

#### 6.3 UserModel 关联关系（预加载）

| 属性 | 类型 | 加载策略 | 说明 |
|------|------|---------|------|
| `dept` | DeptModel \| None | selectin | 所属部门对象 |
| `roles` | list[RoleModel] | selectin | 角色列表（通过sys_user_roles中间表） |
| `positions` | list[PositionModel] | selectin | 岗位列表（通过sys_user_positions中间表） |
| `tenant` | TenantModel \| None | selectin | 所属租户对象 |

### 7. auth.user 关联对象的详细字段

通过 `auth.user` 可以进一步获取关联对象的具体字段：

#### 7.1 auth.user.roles — 角色信息

通过 `auth.user.roles` 可获取角色列表，每个 RoleModel 的可用字段：

| 访问路径 | 类型 | 说明 |
|----------|------|------|
| `auth.user.roles[i].id` | int | 角色ID |
| `auth.user.roles[i].name` | str | 角色名称 |
| `auth.user.roles[i].code` | str | 角色编码 |
| `auth.user.roles[i].data_scope` | int | 数据权限范围（1:仅本人 2:本部门 3:本部门及以下 4:全部 5:自定义） |
| `auth.user.roles[i].status` | int | 角色状态(0:启用 1:停用) |
| `auth.user.roles[i].menus` | list[MenuModel] | 角色关联的菜单列表 |
| `auth.user.roles[i].menus[j].id` | int | 菜单ID |
| `auth.user.roles[i].menus[j].permission` | str \| None | 菜单权限标识（如"module_system:user:create"） |
| `auth.user.roles[i].menus[j].status` | int | 菜单状态 |

#### 7.2 auth.user.dept — 部门信息

通过 `auth.user.dept` 可获取部门对象（需判断不为 None），DeptModel 的可用字段：

| 访问路径 | 类型 | 说明 |
|----------|------|------|
| `auth.user.dept.id` | int | 部门ID |
| `auth.user.dept.name` | str | 部门名称 |
| `auth.user.dept.code` | str | 部门编码 |
| `auth.user.dept.leader` | str \| None | 部门负责人 |
| `auth.user.dept.parent_id` | int \| None | 父部门ID |
| `auth.user.dept.sort` | int | 部门排序 |
| `auth.user.dept.status` | int | 部门状态(0:启用 1:停用) |

#### 7.3 auth.user.positions — 岗位信息

通过 `auth.user.positions` 可获取岗位列表，每个 PositionModel 的可用字段：

| 访问路径 | 类型 | 说明 |
|----------|------|------|
| `auth.user.positions[i].id` | int | 岗位ID |
| `auth.user.positions[i].name` | str | 岗位名称 |
| `auth.user.positions[i].code` | str | 岗位编码 |
| `auth.user.positions[i].sort` | int | 岗位排序 |
| `auth.user.positions[i].status` | int | 岗位状态(0:启用 1:停用) |

#### 7.4 auth.user.tenant — 租户信息

通过 `auth.user.tenant` 可获取租户对象（需判断不为 None），TenantModel 的可用字段：

| 访问路径 | 类型 | 说明 |
|----------|------|------|
| `auth.user.tenant.id` | int | 租户ID |
| `auth.user.tenant.name` | str | 租户名称 |
| `auth.user.tenant.code` | str | 租户编码 |
| `auth.user.tenant.package_id` | int \| None | 关联套餐ID |
| `auth.user.tenant.status` | int | 租户状态 |

### 8. 请求上下文中的用户信息

除了通过 `auth` 获取用户信息外，还可以通过 `request.state.ctx`（RequestContext）获取会话级别的用户信息：

文件：`app/core/request_context.py`

| 属性 | 类型 | 说明 |
|------|------|------|
| `request.state.ctx.session_id` | str \| None | JWT 会话ID |
| `request.state.ctx.user_id` | int \| None | 用户ID |
| `request.state.ctx.user_username` | str \| None | 用户名 |
| `request.state.ctx.session_info` | dict \| None | Redis 会话信息字典 |
| `request.state.ctx.jwt_user_info` | dict \| None | JWT + Redis 解析的用户信息 |
| `request.state.ctx.login_location` | str \| None | 登录地理位置 |

通过 ContextVar 也可以获取租户ID：

| 方法 | 说明 |
|------|------|
| `get_current_tenant_id()` | 从 ContextVar 获取当前租户ID（由 TenantMiddleware 设置） |

### 9. AuthSchema 结构

文件：`app/core/base_schema.py`

| 属性 | 类型 | 说明 |
|------|------|------|
| `user` | Any (实为 UserModel) | 当前用户ORM实例（全量预加载，含角色/菜单/部门/岗位/租户关系） |
| `check_data_scope` | bool | 是否检查数据权限，默认True；登录/注册等场景设为False |
| `db` | AsyncSession \| None | 请求级数据库会话，供CRUD写操作使用 |
| `tenant_id` | int \| None | 当前租户ID，用于租户数据隔离和套餐权限约束 |
| `get_user()` | → UserModel \| None | 类型化的用户访问方法（推荐使用，有IDE类型推断） |

### 10. auth 中可获取的用户信息完整路径一览

以下表格汇总了通过 `auth` 可以获取的所有用户相关信息的访问路径：

#### 10.1 直接从 AuthSchema 获取

| 访问路径 | 类型 | 说明 |
|----------|------|------|
| `auth.user` | UserModel | 当前用户ORM实例 |
| `auth.get_user()` | UserModel \| None | 类型化的用户访问方法（推荐） |
| `auth.tenant_id` | int \| None | 当前租户ID |
| `auth.db` | AsyncSession \| None | 请求级事务数据库会话 |
| `auth.check_data_scope` | bool | 是否启用数据权限过滤 |

#### 10.2 从 auth.user 获取的基本信息

| 访问路径 | 类型 | 说明 |
|----------|------|------|
| `auth.user.id` | int | 用户主键ID |
| `auth.user.uuid` | str | 用户UUID全局唯一标识 |
| `auth.user.username` | str | 登录账号 |
| `auth.user.password` | str | 密码哈希值（敏感信息） |
| `auth.user.name` | str | 昵称/姓名 |
| `auth.user.mobile` | str \| None | 手机号 |
| `auth.user.email` | str \| None | 邮箱 |
| `auth.user.avatar` | str \| None | 头像URL |
| `auth.user.gender` | str \| None | 性别（0:男 1:女 2:未知） |
| `auth.user.is_superuser` | bool | 是否超级管理员 |
| `auth.user.status` | int | 状态(0:启用 1:停用) |
| `auth.user.description` | str \| None | 备注/描述 |
| `auth.user.dept_id` | int \| None | 所属部门ID |
| `auth.user.tenant_id` | int | 所属租户ID |
| `auth.user.last_login` | datetime \| None | 最后登录时间 |
| `auth.user.gitee_login` | str \| None | Gitee OAuth 登录标识 |
| `auth.user.github_login` | str \| None | Github OAuth 登录标识 |
| `auth.user.wx_login` | str \| None | 微信 OAuth 登录标识 |
| `auth.user.qq_login` | str \| None | QQ OAuth 登录标识 |

#### 10.3 从 auth.user 获取的审计字段

| 访问路径 | 类型 | 说明 |
|----------|------|------|
| `auth.user.is_deleted` | bool | 软删除标记 |
| `auth.user.created_time` | datetime | 创建时间 |
| `auth.user.updated_time` | datetime | 更新时间 |
| `auth.user.deleted_time` | datetime \| None | 删除时间 |
| `auth.user.created_id` | int \| None | 创建人ID |
| `auth.user.updated_id` | int \| None | 更新人ID |
| `auth.user.deleted_id` | int \| None | 删除人ID |

---

## 二、ModelMixin 如何设置值

### 1. Mixin 继承体系

`KnowledgeBasesModel` 继承了三个 Mixin：

```python
class KnowledgeBasesModel(ModelMixin, UserMixin, TenantMixin):
```

文件：`app/core/base_model.py`

### 2. ModelMixin 字段与值设置机制

`ModelMixin` 提供基础数据字段：

| 字段 | 类型 | 默认值/自动值 | 说明 |
|------|------|-------------|------|
| `id` | int | autoincrement | 主键ID，数据库自增 |
| `uuid` | str | `uuid4_str` | 全局唯一标识，**创建时由默认值函数自动生成** |
| `is_deleted` | bool | `False` | 软删除标记，默认未删除 |
| `created_time` | datetime | `datetime.now` | 创建时间，**创建时由默认值函数自动填充** |
| `updated_time` | datetime | `datetime.now` + `onupdate=datetime.now` | 更新时间，**创建时自动填充，每次更新时自动刷新** |
| `deleted_time` | datetime \| None | `None` | 删除时间，软删除时由 CRUD 层手动设置 |

**关键机制**：`uuid`、`created_time`、`updated_time` 的值由 SQLAlchemy `mapped_column` 的 `default` 参数指定函数自动生成，**不需要业务代码手动赋值**：

```python
uuid: Mapped[str] = mapped_column(String(64), default=uuid4_str, ...)      # 自动生成UUID
created_time: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, ...)  # 自动填充当前时间
updated_time: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, onupdate=datetime.now, ...)  # 自动填充+自动更新
```

### 3. UserMixin 字段与值设置机制

`UserMixin` 提供用户审计字段：

| 字段 | 类型 | 默认值 | 设置方式 | 说明 |
|------|------|--------|---------|------|
| `created_id` | int \| None | `None` | **CRUD 层自动设置** | 创建人ID，创建时由 `CRUDBase.create` 自动填充 `auth.user.id` |
| `updated_id` | int \| None | `None` | **CRUD 层自动设置** | 更新人ID，创建/更新时由 `CRUDBase` 自动填充 `auth.user.id` |
| `deleted_id` | int \| None | `None` | **CRUD 层自动设置** | 删除人ID，软删除时由 `CRUDBase._soft_delete_values` 自动填充 |

**CRUD 层自动设置逻辑**（`base_crud.py`）：

```python
# create 方法中
if self.auth and self.auth.user:
    if hasattr(obj, "created_id"):
        setattr(obj, "created_id", self.auth.user.id)
    if hasattr(obj, "updated_id"):
        setattr(obj, "updated_id", self.auth.user.id)

# update 方法中
if self.auth and self.auth.user and hasattr(obj, "updated_id"):
    setattr(obj, "updated_id", self.auth.user.id)

# delete（软删除）方法中 → _soft_delete_values
def _soft_delete_values(self) -> dict:
    data = {"is_deleted": True, "deleted_time": datetime.now()}
    if self.auth and self.auth.user:
        data["deleted_id"] = self.auth.user.id
    return data
```

**关系字段**（ORM relationship，自动关联查询）：

| 关系 | 类型 | 加载策略 | 说明 |
|------|------|---------|------|
| `created_by` | UserModel \| None | `selectin` | 创建人信息，通过 `created_id` 关联 |
| `updated_by` | UserModel \| None | `selectin` | 更新人信息，通过 `updated_id` 关联 |
| `deleted_by` | UserModel \| None | `selectin` | 删除人信息，通过 `deleted_id` 关联 |

### 4. TenantMixin 字段与值设置机制

`TenantMixin` 提供租户隔离字段：

| 字段 | 类型 | 默认值 | 设置方式 | 说明 |
|------|------|--------|---------|------|
| `tenant_id` | int | `1` | **CRUD 层自动设置** | 租户ID，创建时由 `CRUDBase.create` 自动填充当前租户 |

**CRUD 层自动设置逻辑**：

```python
# create 方法中
if self.auth and self.auth.user:
    if hasattr(obj, "tenant_id"):
        if not self.auth.user.is_superuser or getattr(obj, "tenant_id", None) is None:
            setattr(obj, "tenant_id", self.auth.tenant_id or self.auth.user.tenant_id)
```

**租户隔离查询逻辑**：

- 非超管查询时自动添加 `WHERE tenant_id = 当前租户ID` 条件
- 平台共享数据模型（`__platform_data_shared__ = True`）额外允许访问 `tenant_id=1` 的平台数据
- DML 操作（update/delete）也带租户条件，防止跨租户操作

**关系字段**：

| 关系 | 类型 | 加载策略 | 说明 |
|------|------|---------|------|
| `tenant_by` | TenantModel \| None | `selectin` | 租户信息，通过 `tenant_id` 关联 |

### 5. 值设置总结

| 字段类别 | 字段 | 赋值时机 | 赋值方式 | 业务代码是否需要手动赋值 |
|---------|------|---------|---------|----------------------|
| **ModelMixin** | id | INSERT | 数据库自增 | ❌ 不需要 |
| **ModelMixin** | uuid | INSERT | SQLAlchemy default 函数 | ❌ 不需要 |
| **ModelMixin** | is_deleted | INSERT | SQLAlchemy default=False | ❌ 不需要 |
| **ModelMixin** | created_time | INSERT | SQLAlchemy default=datetime.now | ❌ 不需要 |
| **ModelMixin** | updated_time | INSERT/UPDATE | default + onupdate=datetime.now | ❌ 不需要 |
| **ModelMixin** | deleted_time | DELETE | CRUD 层手动设置 | ❌ 不需要 |
| **UserMixin** | created_id | INSERT | CRUD ️ setattr | ❌ 不需要 |
| **UserMixin** | updated_id | INSERT/UPDATE | CRUD 层 setattr | ❌ 不需要 |
| **UserMixin** | deleted_id | DELETE | CRUD 层 _soft_delete_values | ❌ 不需要 |
| **TenantMixin** | tenant_id | INSERT | CRUD 层 setattr | ❌ 不需要 |

**核心结论**：所有 Mixin 提供的基础字段均由框架自动管理（数据库自增/SQLAlchemy default/CRUD层自动填充），**业务代码（Service/Schema）无需手动赋值**。

---

## 三、在 Service 中获取用户信息的具体示例

### 示例1：获取当前用户ID

```python
@classmethod
async def create_knowledge_bases_service(cls, auth: AuthSchema, data: KnowledgeBasesCreateSchema) -> dict:
    # 方式1：直接访问（无类型提示）
    user_id = auth.user.id

    # 方式2：类型安全访问（推荐）
    user = auth.get_user()
    if user:
        user_id = user.id
```

### 示例2：获取当前租户ID

```python
# 方式1：从 auth 直接获取（认证前也可用）
tenant_id = auth.tenant_id

# 方式2：从 user 获取（需要认证后）
tenant_id = auth.user.tenant_id
```

### 示例3：判断是否超管

```python
is_superuser = auth.user.is_superuser
```

### 示例4：获取用户角色、部门和岗位信息（预加载）

```python
user = auth.get_user()
if user:
    roles = user.roles           # list[RoleModel]
    dept = user.dept             # DeptModel | None
    positions = user.positions   # list[PositionModel]
    tenant = user.tenant         # TenantModel | None

    # 获取角色详细字段
    for role in roles:
        role_id = role.id              # 角色ID
        role_name = role.name          # 角色名称
        role_code = role.code          # 角色编码
        data_scope = role.data_scope   # 数据权限范围(1-5)

    # 获取部门详细字段
    if dept:
        dept_name = dept.name          # 部门名称
        dept_code = dept.code          # 部门编码
        dept_leader = dept.leader      # 部门负责人

    # 获取岗位详细字段
    for pos in positions:
        pos_name = pos.name            # 岗位名称
        pos_code = pos.code            # 岗位编码

    # 获取租户详细字段
    if tenant:
        tenant_name = tenant.name      # 租户名称
        tenant_code = tenant.code      # 租户编码
```

### 示例5：在 Service 中根据用户信息做业务逻辑

```python
@classmethod
async def create_knowledge_bases_service(cls, auth: AuthSchema, data: KnowledgeBasesCreateSchema) -> dict:
    user = auth.get_user()
    if not user:
        raise CustomException(msg="用户信息不存在")

    # 业务逻辑：超管可以创建所有类型，普通用户受限制
    if not user.is_superuser and data.kb_type == "advanced":
        raise CustomException(msg="仅超管可创建高级知识库")

    # 业务逻辑：记录操作日志
    logger.info(f"用户 {user.username}(ID:{user.id}) 创建知识库: {data.name}")

    obj = await KnowledgeBasesCRUD(auth).create_knowledge_bases_crud(data=data)
    ...
```

---

## 四、关键文件索引

| 文件 | 路径 | 作用 |
|------|------|------|
| AuthSchema 定义 | `app/core/base_schema.py` | 认证信息模型，包含 user/db/tenant_id |
| AuthPermission | `app/core/dependencies.py` | 权限验证依赖注入类 |
| get_current_user | `app/core/dependencies.py` | JWT解码→Redis→DB→组装AuthSchema |
| RequestContext | `app/core/request_context.py` | 请求上下文数据类 |
| CRUDBase | `app/core/base_crud.py` | CRUD基类，自动填充审计/租户字段 |
| ModelMixin | `app/core/base_model.py` | 基础字段Mixin（id/uuid/时间/软删除） |
| UserMixin | `app/core/base_model.py` | 用户审计字段Mixin（created_id等） |
| TenantMixin | `app/core/base_model.py` | 租户隔离字段Mixin（tenant_id） |
| UserModel | `app/api/v1/module_system/user/model.py` | 用户ORM模型 |
| RoleModel | `app/api/v1/module_system/role/model.py` | 角色ORM模型 |
| DeptModel | `app/api/v1/module_system/dept/model.py` | 部门ORM模型 |
| PositionModel | `app/api/v1/module_system/position/model.py` | 岗位ORM模型 |
| TenantModel | `app/api/v1/module_system/tenant/model.py` | 租户ORM模型 |
| MenuModel | `app/api/v1/module_system/menu/model.py` | 菜单ORM模型 |
| RequestContext | `app/core/request_context.py` | 请求上下文数据类 |
| Permission | `app/core/permission.py` | 数据权限过滤类 |
| KnowledgeBasesModel | `app/plugin/module_knowledge/knowledge_base/model.py` | 知识库ORM模型 |
| KnowledgeBasesCRUD | `app/plugin/module_knowledge/knowledge_base/crud.py` | 知识库CRUD层 |
| KnowledgeBasesService | `app/plugin/module_knowledge/knowledge_base/service.py` | 知识库Service层 |
| Controller | `app/plugin/module_knowledge/knowledge_base/controller.py` | 知识库Controller层 |
