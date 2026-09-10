# 数据权限（Data Scope）使用指南

目标：业务模块**默认即拥有数据权限过滤**，绝大多数场景无需编写任何权限代码。本文说明如何在新模块中启用、如何配置角色的数据范围、如何切换过滤策略，以及如何关闭过滤。

## 1. 机制概述

FastapiAdmin 的数据权限采用 **CRUD 层查询条件注入 + 角色表 `data_scope` 字段 + 模型策略模式**，不是装饰器或中间件。

- `CRUDBase` 的每个查询方法（`get` / `get_list` / `page` / `count` / `tree_list`）都会自动调用 `__filter_permissions()`（`backend/app/core/base_crud.py:479`），给 SQLAlchemy `Select` 追加 `WHERE` 条件。
- 过滤逻辑集中在 `Permission` 类（`backend/app/core/permission.py:11`）。
- 角色表 `sys_role.data_scope`（`backend/app/api/v1/module_system/role/model.py:88`）决定数据范围，用户所有角色的范围取**并集**。
- 模型通过类属性 `__permission_strategy__` 选择过滤策略，默认 `DATA_SCOPE`。

数据权限会与**租户隔离**（自动 `WHERE tenant_id=当前租户`）和**软删除**（`WHERE is_deleted=False`）叠加生效。

## 2. 数据范围的五种取值

`sys_role.data_scope` 取值如下，常量定义在 `backend/app/core/permission.py:18`：

| 值  | 常量                        | 含义                                             |
| --- | --------------------------- | ------------------------------------------------ |
| 1   | `DATA_SCOPE_SELF`           | 仅本人创建的数据（`created_id == user.id`）      |
| 2   | `DATA_SCOPE_DEPT`           | 本部门创建的数据（经 `created_by.dept_id` 关联） |
| 3   | `DATA_SCOPE_DEPT_AND_CHILD` | 本部门及所有下级部门（递归收集子部门）           |
| 4   | `DATA_SCOPE_ALL`            | 全部数据（不过滤）                               |
| 5   | `DATA_SCOPE_CUSTOM`         | 自定义部门集合，通过 `sys_role_depts` 关联表指定 |

要点：

- 用户**任一角色**为 `全部(4)`，即不限制。
- 部门级过滤通过创建人关系：业务模型继承 `UserMixin` 后每行带 `created_by` 关系，过滤时关联 `created_by.dept_id`；`UserModel` 本身直接过滤 `dept_id`。
- 自定义(5)按 `sys_role_depts` 关联的部门过滤；本部门及以下(3)通过 `backend/app/utils/common_util.py` 的 `get_child_recursion` 递归收集子部门。
- 超级管理员或 `check_data_scope=False` 时不过滤。

## 3. 在新业务模块中启用数据权限（默认即启用）

无需编写权限代码，满足以下三点即可：

### 3.1 模型继承标准 Mixin

```python
from app.core.base_model import ModelMixin, UserMixin, TenantMixin

class KnowledgeBasesModel(ModelMixin, UserMixin, TenantMixin):
    __tablename__: str = "knowledge_bases"
    # 不显式覆盖 __permission_strategy__ → 继承默认值 DATA_SCOPE
```

`ModelMixin` 提供 `is_deleted` 等基础字段，`UserMixin` 提供 `created_id` / `created_by` / `updated_id` 等审计字段与创建人关系，`TenantMixin` 提供 `tenant_id`。参考 `backend/app/plugin/module_knowledge/knowledge_base/model.py:10`。

### 3.2 CRUD 继承 CRUDBase 并传入 auth

```python
from app.core.base_crud import CRUDBase
from app.core.base_schema import AuthSchema

class XxxCRUD(CRUDBase[XxxModel]):
    def __init__(self, auth: AuthSchema) -> None:
        super().__init__(model=XxxModel, auth=auth)
```

### 3.3 Controller 用 AuthPermission 注入 auth

```python
from app.core.dependencies import AuthPermission
from fastapi import Depends

@router.get("/list")
async def list_xxx(
    auth: AuthSchema = Depends(AuthPermission(["module_xxx:xxx:query"])),
):
    return await XxxService(auth).list_service()
```

完成以上三步后，该模块所有 `get` / `get_list` / `page` / `count` / `tree_list` 查询会自动按当前用户角色的 `data_scope` 过滤，并叠加租户隔离与软删除。

## 4. 配置角色的数据范围

### 4.1 前端操作

在 **角色管理 → 授权抽屉** 配置。UI 位于 `frontend/web/src/views/module_system/role/components/FaPermissonDrawer.vue:12`：左侧"数据授权"面板包含一个 `data_scope` 下拉选择（5 个选项，`FaPermissonDrawer.vue:36`），当选择"自定义(5)"时显示部门树供勾选（`FaPermissonDrawer.vue:47`）。

### 4.2 接口

`PUT /system/role/permission`（`backend/app/api/v1/module_system/role/controller.py:115`，需要 `module_system:role:permission` 权限）。请求体 `RolePermissionSettingSchema`（`backend/app/api/v1/module_system/role/schema.py:64`）含 `data_scope`、`role_ids`、`menu_ids`、`dept_ids`。

Service 逻辑 `set_permission()`（`backend/app/api/v1/module_system/role/service.py:150`）：

1. 用 `RoleCRUD.set(...)` 设置各角色的 `data_scope`。
2. 若 `data_scope == 5`，用 `set_role_depts_crud()`（`backend/app/api/v1/module_system/role/crud.py:46`）全量替换 `sys_role_depts` 关联部门；否则清空关联。

`data_scope` 取值由 `role_permission_request_validator()`（`backend/app/core/validator.py:272`）校验，必须为 1–5。

## 5. 切换模型的过滤策略

在模型类上覆盖 `__permission_strategy__` 即可，策略枚举定义于 `backend/app/common/enums.py:114`：

```python
from app.common.enums import PermissionFilterStrategy

class XxxModel(ModelMixin, UserMixin, TenantMixin):
    __tablename__ = "xxx"
    __permission_strategy__ = PermissionFilterStrategy.OWN  # 仅本人
```

可选策略：

| 策略                 | 处理函数                    | 适用模型       | 行为                               |
| -------------------- | --------------------------- | -------------- | ---------------------------------- |
| `DATA_SCOPE`（默认） | `__filter_by_data_scope`    | 大多数业务模型 | 按角色 `data_scope` 规则过滤       |
| `MENU_AUTH`          | `__filter_by_menu_auth`     | `MenuModel`    | 按角色-菜单绑定 + 租户套餐约束过滤 |
| `DEPT_RELATION`      | `__filter_by_dept_relation` | `DeptModel`    | 按用户可见部门过滤部门树           |
| `USER_BINDING`       | `__filter_by_user_binding`  | `RoleModel`    | 仅列出当前用户绑定的角色           |
| `OWN`                | `__filter_by_own`           | —              | 严格 `created_id == user.id`       |

已有覆盖示例：`role/model.py:81`（`USER_BINDING`）、`dept/model.py:29`（`DEPT_RELATION`）、`menu/model.py:28`（`MENU_AUTH`）、`tenant/model.py:25`。

## 6. 关闭数据权限的场景

登录、注册、初始化脚本、跨租户订单查询等不应被过滤的场景，显式构造不带过滤的 auth：

```python
from app.core.base_schema import AuthSchema

auth = AuthSchema(db=db, check_data_scope=False)
```

实例参考：

- `backend/app/api/v1/module_system/auth/service.py:125`
- `backend/app/api/v1/module_system/user/controller.py:89`
- `backend/app/api/v1/module_platform/order/controller.py:124`
- `backend/app/api/v1/module_system/params/service.py:299`
- `backend/app/api/v1/module_system/dict/service.py:353`

## 7. 与其他权限层的关系

数据权限是项目多层权限框架的一环，与其他层叠加生效：

| 层级                  | 机制                                                                                                   | 关键位置                                             |
| --------------------- | ------------------------------------------------------------------------------------------------------ | ---------------------------------------------------- |
| 菜单/按钮权限（RBAC） | 角色绑定菜单（`sys_role_menus`），菜单带 `permission` 标识，Controller 用 `AuthPermission([...])` 校验 | `backend/app/core/dependencies.py:316`               |
| 数据权限（数据范围）  | 角色 `data_scope` + `sys_role_depts`，CRUD 层查询条件注入                                              | `backend/app/core/permission.py`、`base_crud.py:479` |
| 租户隔离              | `TenantMixin.tenant_id`，CRUD 自动 `WHERE tenant_id=当前租户`，平台共享数据额外允许 `tenant_id=1`      | `base_crud.py:489-507`、`base_model.py:118`          |
| 套餐权限（SaaS）      | 租户绑定套餐，套餐约束可用菜单 ID，菜单查询与角色授权时双向过滤                                        | `dependencies.py:293,376`、`role/crud.py:33`         |
| 超管豁免              | `is_superuser` 直接通过所有检查                                                                        | `dependencies.py:348`、`permission.py:67`            |
| 审计字段              | `UserMixin` 的 `created_id` / `updated_id` / `deleted_id` 自动填充                                     | `base_crud.py:351-359,400`                           |
| 软删除                | `ModelMixin.is_deleted`，查询自动 `WHERE is_deleted=False`                                             | `base_crud.py:512`                                   |

## 8. 相关代码索引

### 核心过滤基础设施

- `backend/app/core/permission.py:11` — `Permission` 类与全部过滤处理函数
- `backend/app/core/permission.py:18` — 数据范围常量（1–5）
- `backend/app/core/permission.py:39` — `filter_query()` 对外入口
- `backend/app/core/permission.py:52` — `__permission_condition()` 策略分发
- `backend/app/core/permission.py:195` — `__filter_by_data_scope()` 默认策略实现
- `backend/app/core/permission.py:263` — `__get_accessible_dept_ids()` 可见部门计算
- `backend/app/core/base_crud.py:479` — `__filter_permissions()` 查询自动注入
- `backend/app/core/base_crud.py:489` — `_platform_shared_conditions()` 平台共享数据
- `backend/app/core/base_crud.py:500` — `_tenant_dml_where()` DML 租户隔离
- `backend/app/core/base_crud.py:509` — `__build_conditions()` 自动条件（`is_deleted`、`tenant_id`）
- `backend/app/core/dependencies.py:169` — `get_current_user()` 组装 `AuthSchema`
- `backend/app/core/dependencies.py:316` — `AuthPermission` 依赖，`check_data_scope` 开关与超管豁免
- `backend/app/core/base_schema.py:91` — `AuthSchema`（含 `check_data_scope` 字段）
- `backend/app/core/base_model.py:22` — `MappedBase` 默认 `__permission_strategy__`
- `backend/app/core/base_model.py:41` — `ModelMixin` / `UserMixin`（审计字段与创建人关系）
- `backend/app/common/enums.py:114` — `PermissionFilterStrategy` 枚举
- `backend/app/core/validator.py:272` — `data_scope` 取值校验（1–5）

### 角色模块（数据范围配置）

- `backend/app/api/v1/module_system/role/model.py:88` — `sys_role.data_scope` 字段定义
- `backend/app/api/v1/module_system/role/model.py:39` — `RoleDeptsModel`（`sys_role_depts`，仅 `data_scope=5` 使用）
- `backend/app/api/v1/module_system/role/schema.py:64` — `RolePermissionSettingSchema`
- `backend/app/api/v1/module_system/role/service.py:150` — `set_permission()` 设置入口
- `backend/app/api/v1/module_system/role/controller.py:115` — `PUT /system/role/permission`
- `backend/app/api/v1/module_system/role/crud.py:46` — `set_role_depts_crud()`

### 部门模块

- `backend/app/api/v1/module_system/dept/model.py:14` — `DeptModel`（树形结构，`DEPT_RELATION` 策略）
- `backend/app/utils/common_util.py` — `get_child_id_map` / `get_child_recursion` 递归子部门

### 业务模型示例（默认 DATA_SCOPE）

- `backend/app/plugin/module_knowledge/knowledge_base/model.py:10` — `KnowledgeBasesModel`

### 前端

- `frontend/web/src/views/module_system/role/components/FaPermissonDrawer.vue:12` — 角色授权抽屉（数据范围选择 + 部门树）
- `frontend/web/src/views/module_system/role/index.vue:81` — 角色列表 `data_scope` 列展示
- `frontend/web/src/api/module_system/role.ts:53` — `setPermission()` API 客户端
