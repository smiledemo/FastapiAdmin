# KnowledgeFiles 数据库操作方式

本文说明知识文件数据的几种访问方式，以及认证、租户和事务边界。选择方式时先区分两个问题：

1. 是否需要当前用户的权限与租户上下文？
2. 是否要使用项目的 `CRUDBase` 通用查询和写入方法？

| 方式 | 认证 | 数据库入口 | 适用场景 |
| --- | --- | --- | --- |
| 带 `auth` 的 CRUD | 有 | `KnowledgeFilesCRUD(auth)`，会话来自 `auth.db` | 面向用户的接口，需数据权限、租户隔离和审计字段 |
| 无 `auth` 的 CRUD | 无 | `KnowledgeFilesCRUD(session=...)`，当前需先扩展其构造函数 | 后台任务、定时任务、受控内部流程 |
| 直接使用 SQLAlchemy | 可有可无 | `AsyncSession` | 特殊查询或 CRUD 不便表达的操作；过滤条件由调用方负责 |

`auth` 是权限上下文，不是数据库会话本身。无认证时仍必须提供有效的 `AsyncSession`。

### 会话与事务

`async_db_session()` 负责创建并关闭 `AsyncSession`。SQLAlchemy 通常会在会话首次执行数据库操作时自动开启事务（autobegin）；退出会话上下文会关闭会话，但不能依赖它自动提交写入，未提交的事务会回滚。

需要写入数据时，推荐显式使用 `session.begin()`：正常退出事务块时提交，块内发生异常时回滚。这样一组操作具有明确的原子性：

```python
async with async_db_session() as session:
    async with session.begin():
        # 查询和写入；全部成功则提交，异常则回滚
        ...
```

纯只读操作通常可以不显式写 `begin()`，但查询仍可能触发自动开启事务。FastAPI 的 `db_getter` 已在请求级会话上包裹 `session.begin()`；依赖注入得到的会话不要再嵌套调用 `begin()`。

## 1. 带认证 CRUD：用户请求

知识文件用户接口应通过项目的认证依赖取得 `AuthSchema`，再传给 CRUD。`auth.db` 是请求级会话；`db_getter` 在请求范围管理事务。

```python
from typing import Annotated

from fastapi import Depends

from app.core.base_schema import AuthSchema
from app.core.dependencies import AuthPermission
from app.plugin.module_knowledge.knowledge_file.crud import KnowledgeFilesCRUD


@router.get("/files")
async def list_files(
    auth: Annotated[AuthSchema, Depends(AuthPermission(["module_knowledge:file:query"]))],
):
    page = await KnowledgeFilesCRUD(auth).page(
        offset=0,
        limit=20,
        order_by=[{"id": "desc"}],
        search={"kb_id": "knowledge-base-id"},
    )
    return page
```

使用 `auth` 时，`CRUDBase` 的通用查询会自动过滤软删除记录，并应用数据权限及适用的租户条件。通用 `create` 会填充可用的租户及创建/更新人字段；`delete`、`set` 等 DML 会按适用情形限制租户。超级管理员和平台共享数据另有相应规则。

## 2. 无认证 CRUD：后台任务或内部流程

### 2.1 `CRUDBase` 支持 `session`

`CRUDBase` 可直接用 `session` 初始化。项目的 `async_db_session` 提供独立会话；后台任务中可用事务块保证一组操作一起提交或回滚：

新建实体的 CRUD 可以采用下面的构造方式：

```python
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_crud import CRUDBase
from .model import TaskRecordModel
from .schema import TaskRecordCreateSchema, TaskRecordUpdateSchema


class TaskRecordCRUD(
    CRUDBase[TaskRecordModel, TaskRecordCreateSchema, TaskRecordUpdateSchema]
):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(model=TaskRecordModel, session=session)
```

之后在后台任务中传入会话：

```python
from app.core.database import async_db_session
from app.plugin.module_example.task_record.crud import TaskRecordCRUD


async def process_records() -> None:
    async with async_db_session() as session:
        async with session.begin():
            crud = TaskRecordCRUD(session=session)
            page = await crud.page(
                offset=0,
                limit=50,
                order_by=[{"id": "asc"}],
                search={"tenant_id": 7, "status": "pending"},
            )
            for record in page.items:
                # 处理记录
                pass
```

`get`、`get_list`、`page`、`count`、`create`、`update`、`delete`、`set` 等通用方法均可通过传入 `session` 使用。通用查询仍会自动过滤 `is_deleted=True` 的记录；但没有 `auth` 时不会自动追加数据权限或租户范围，也不会填充租户和审计人字段。多租户任务必须显式带上可信的 `tenant_id` 条件；写操作也要自行校验目标记录范围。

### 2.2 `KnowledgeFilesCRUD` 当前的构造限制

目前仓库中的 `KnowledgeFilesCRUD.__init__` 只接受 `auth`，所以如下写法**当前不能运行**：

```python
KnowledgeFilesCRUD(session=session)  # TypeError：构造函数不接受 session
```

若确实需要用它执行无认证通用 CRUD，可将构造函数改为同时接受 `auth` 和 `session`，并把两者交给基类：

```python
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_crud import CRUDBase
from app.core.base_schema import AuthSchema
from .model import KnowledgeFilesModel
from .schema import KnowledgeFilesCreateSchema, KnowledgeFilesUpdateSchema


class KnowledgeFilesCRUD(
    CRUDBase[KnowledgeFilesModel, KnowledgeFilesCreateSchema, KnowledgeFilesUpdateSchema]
):
    def __init__(
        self,
        auth: AuthSchema | None = None,
        session: AsyncSession | None = None,
    ) -> None:
        super().__init__(model=KnowledgeFilesModel, auth=auth, session=session)
```

基类优先使用显式传入的 `session`，否则使用 `auth.db`。两者都未提供时会抛出 `RuntimeError`。扩展构造函数后，通用方法可这样调用：

```python
async with async_db_session() as session:
    async with session.begin():
        crud = KnowledgeFilesCRUD(session=session)
        page = await crud.page(
            offset=0,
            limit=100,
            order_by=[{"id": "desc"}],
            search={"tenant_id": tenant_id, "kb_id": kb_id},
        )
```

上例中的 `tenant_id` 需来自受信任的任务配置或已验证的业务上下文，不能直接信任外部请求参数。无 `auth` 的 `clear()` 会影响模型全表范围，除非业务明确要求全表处理，否则不要使用。

### 2.3 FastAPI 内部接口：注入 session，不传 auth

确属内部且访问范围已在其他位置受控的接口，可以注入 `db_getter` 提供的请求级会话。此依赖已管理事务，不要再次对该会话调用 `session.begin()`：

```python
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import db_getter
from app.plugin.module_example.task_record.crud import TaskRecordCRUD


@router.get("/internal/task-records/{record_id}")
async def get_internal_record(
    record_id: int,
    db: Annotated[AsyncSession, Depends(db_getter)],
):
    return await TaskRecordCRUD(session=db).get_or_404(id=record_id)
```

当前 `KnowledgeFilesCRUD` 的构造函数限制同样适用；要传 `session`，需先按 2.2 节扩展它。

## 3. 直接使用 SQLAlchemy

当需要自定义 SQL、聚合或 CRUD 基类不适用时，可直接使用 `AsyncSession`。此时 `CRUDBase` 不会替你追加软删除、租户或数据权限条件，查询和写入范围均由调用方负责。

```python
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.plugin.module_knowledge.knowledge_file.model import KnowledgeFilesModel


async def list_kb_files(session: AsyncSession, tenant_id: int, kb_id: str):
    stmt = (
        select(KnowledgeFilesModel)
        .where(
            KnowledgeFilesModel.tenant_id == tenant_id,
            KnowledgeFilesModel.kb_id == kb_id,
            KnowledgeFilesModel.is_deleted.is_(False),
        )
        .order_by(KnowledgeFilesModel.id.desc())
    )
    result = await session.execute(stmt)
    return result.scalars().all()
```

后台调用示例：

```python
async with async_db_session() as session:
    async with session.begin():
        files = await list_kb_files(session, tenant_id=7, kb_id="kb-123")
```

直接 SQL 并不因函数中出现 `auth` 就自动获得权限过滤；若用于用户请求，需显式验证知识库/租户访问权限，并在 SQL 中加入正确的范围条件。对于标准用户 CRUD，优先使用带 `auth` 的 CRUD。

## 4. 自定义 CRUD 方法内部创建 session

有些后台专用方法可以不接收调用方的 `session`，而是在方法内部使用 `async_db_session()` 创建并关闭会话。这种方式适合独立运行、事务边界清晰的任务方法；调用方不需要再创建数据库会话。

```python
from app.core.database import async_db_session
from app.plugin.module_knowledge.knowledge_file.model import KnowledgeFilesModel
from sqlalchemy import select


# 将以下方法添加到 KnowledgeFilesCRUD 中；此处展示方法主体，省略现有构造函数。
class KnowledgeFilesCRUD:
    @classmethod
    async def list_pending_for_tenant(cls, tenant_id: int) -> list[KnowledgeFilesModel]:
        async with async_db_session() as session:
            stmt = select(KnowledgeFilesModel).where(
                KnowledgeFilesModel.tenant_id == tenant_id,
                KnowledgeFilesModel.status == "pending",
                KnowledgeFilesModel.is_deleted.is_(False),
            )
            result = await session.execute(stmt)
            return list(result.scalars().all())

    @classmethod
    async def mark_processed(cls, file_id: str, tenant_id: int) -> bool:
        async with async_db_session() as session:
            async with session.begin():
                stmt = select(KnowledgeFilesModel).where(
                    KnowledgeFilesModel.file_id == file_id,
                    KnowledgeFilesModel.tenant_id == tenant_id,
                    KnowledgeFilesModel.is_deleted.is_(False),
                )
                record = (await session.execute(stmt)).scalar_one_or_none()
                if record is None:
                    return False
                record.status = "completed"  # 修改已加载的 ORM 对象；Session 会追踪此字段变化。
                await session.flush()  # 立即把 UPDATE 发给数据库，但不提交；提交由 begin 块正常退出时完成。
                return True
```

下面是另一种常见写法：自定义方法内部打开会话，按业务键查询后执行创建或更新：

```python
from sqlalchemy import select

from app.core.database import async_db_session
from app.plugin.module_knowledge.knowledge_file.model import KnowledgeFilesModel


# 作为 KnowledgeFilesCRUD 的自定义方法；示例省略类的其他方法和构造函数。
class KnowledgeFilesCRUD:
    @staticmethod
    def _sanitize_data(data: dict) -> dict:
        # 实际项目中只保留允许写入的字段，并清理/校验对应值。
        allowed = {"kb_id", "filename", "status", "tenant_id"}
        return {key: value for key, value in data.items() if key in allowed}

    @classmethod
    async def upsert_without_auth(
        cls, file_id: str, data: dict
    ) -> KnowledgeFilesModel:
        sanitized_data = cls._sanitize_data(data)  # 过滤可写字段，避免把任意输入直接赋给模型。
        async with async_db_session() as session:
            async with session.begin():  # 正常退出提交、异常退出回滚；提交前 SQLAlchemy 会自动 flush。
                result = await session.execute(
                    select(KnowledgeFilesModel).where(
                        KnowledgeFilesModel.file_id == file_id,
                        KnowledgeFilesModel.is_deleted.is_(False),
                    )
                )
                existing = result.scalar_one_or_none()  # 查询到 ORM 对象，或在没有匹配项时得到 None。

                if existing is None:
                    record = KnowledgeFilesModel(file_id=file_id, **sanitized_data)
                    session.add(record)  # 将新对象加入会话，事务 flush 时会 INSERT。
                    await session.flush()  # 可选：立即执行 INSERT，但不提交；常规情况事务提交前会自动 flush。
                    return record

                for key, value in sanitized_data.items():
                    setattr(existing, key, value)  # 修改已加载对象的属性，事务 flush 时会 UPDATE。
                await session.flush()  # 可选：立即执行 UPDATE，但不提交；常规情况事务提交前会自动 flush。
                return existing
```

调用方式：

```python
record = await KnowledgeFilesCRUD.upsert_without_auth(
    file_id="file-123",
    data={
        "kb_id": "kb-123",
        "filename": "report.pdf",
        "status": "pending",
        "tenant_id": 7,
    },
)
```

这个示例自行创建的会话与调用方会话相互独立。`file_id` 查询条件本身不提供租户权限；若业务要求租户隔离，应校验可信的 `tenant_id` 并把它加入查询条件，确保创建和更新的归属都正确。若 `file_id` 不是数据库唯一键，并发调用还可能同时查不到并重复插入；应使用唯一约束，并按数据库支持情况采用冲突处理/upsert。

调用时直接使用该方法，不需构造带会话的 CRUD 实例：

```python
files = await KnowledgeFilesCRUD.list_pending_for_tenant(tenant_id=7)
updated = await KnowledgeFilesCRUD.mark_processed(file_id="file-123", tenant_id=7)
```

注意事项：

- 自行创建的会话与调用方现有会话/事务相互独立；不能共享调用方尚未提交的写入，也不能参与其回滚。
- 需要原子提交的写操作应在内部使用 `async with session.begin()`；只读查询通常不必显式开启事务。
- 查询条件、软删除过滤、租户范围、权限校验和审计字段都由方法负责。尤其是 `tenant_id` 必须由可信上下文提供，不能无条件信任外部输入。
- 不要在普通 FastAPI 请求服务方法里为了方便而另开 session；应复用 `auth.db` 或 `db_getter` 注入的请求会话，避免破坏请求事务的一致性。

## 5. 知识文件自定义 CRUD 方法注意事项

`KnowledgeFilesCRUD` 的自定义方法目前会访问 `self.auth.user`，例如 `list_same_name_files`、`get_by_file_id_for_kb`、`page_by_kb_crud` 和 `upsert_for_kb_crud`。当 `auth=None` 时，这些方法可能因访问 `None.user` 而报错。给类增加 `session` 支持并不会自动让这些自定义方法兼容无认证调用。

如果自定义方法要支持两种模式，应先安全判断 `auth`，并将无认证场景需要的租户或其他范围设计成显式参数，例如：

```python
tenant_id = None
if self.auth and self.auth.user and not self.auth.user.is_superuser:
    tenant_id = self.auth.tenant_id

if tenant_id is not None:
    stmt = stmt.where(KnowledgeFilesModel.tenant_id == tenant_id)
```

若无认证任务要求严格限制单租户，不能因为 `tenant_id is None` 就省略租户条件；应由调用方提供必需的租户值，缺失时拒绝执行。自定义 `upsert` 等写方法也需自行维护租户归属、软删除规则与审计字段。

## 6. 选择建议

- 用户可调用的知识库接口：使用 `KnowledgeFilesCRUD(auth)`，保留认证、权限和租户规则。
- 后台脚本/任务中的标准 CRUD：使用 `CRUDBase(session=...)`；当前知识文件 CRUD 需先扩展构造函数，并审查自定义方法的 `auth` 访问。
- 特殊 SQL：直接使用 `AsyncSession`，手动写明软删除、租户和权限范围。
- 独立后台专用方法：可以在方法内部创建 `async_db_session()`，但事务和访问范围必须由该方法完整管理。
- 事务：后台任务通过 `async_db_session()` 获取会话并按需使用 `session.begin()`；FastAPI 请求使用 `db_getter` 时由依赖统一管理。

## 相关实现

- `backend/app/core/base_crud.py`：通用 CRUD、软删除查询条件、权限过滤和租户 DML 条件。
- `backend/app/core/dependencies.py`：`db_getter` 请求级会话与事务。
- `backend/app/core/database.py`：`async_db_session` 会话工厂。
- `backend/app/plugin/module_knowledge/knowledge_file/crud.py`：知识文件专属 CRUD 与自定义方法。
