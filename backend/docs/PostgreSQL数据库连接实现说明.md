# PostgreSQL 数据库连接实现说明

本文基于当前代码整理 PostgreSQL 的配置加载、SQLAlchemy 引擎、请求事务、应用生命周期及 Alembic 迁移实现。后端工作目录为 `backend/`。

## 总览

```text
环境变量 .env.{ENVIRONMENT}
          |
          v
app.config.setting.Settings
  |                         |
  | ASYNC_DB_URI            | DB_URI
  v                         v
postgresql+asyncpg          postgresql+psycopg
  |                         |
  v                         v
异步 AsyncEngine            同步 Engine
  |                         |
  v                         +-- APScheduler 的 SQLAlchemyJobStore
async_sessionmaker
  |
  +-- FastAPI 依赖 db_getter（每个 HTTP 请求一个事务）
  +-- 初始化、后台任务等独立异步会话
```

业务 API 主要通过异步引擎访问 PostgreSQL；同步引擎由模块加载时一并创建，目前供 APScheduler 的 `SQLAlchemyJobStore` 等同步场景使用。

## 配置来源与 PostgreSQL 配置

`app/config/setting.py` 的 `Settings` 继承自 Pydantic Settings，并按以下规则读取环境文件：

```python
env_file = ENV_DIR / f".env.{os.getenv('ENVIRONMENT')}"
```

也就是说，启动进程的系统环境变量 `ENVIRONMENT` 决定加载 `backend/env/.env.dev` 或 `backend/env/.env.prod` 等文件；未设置时，`Settings.ENVIRONMENT` 的默认值只是 `dev`，但选取文件使用的是 `os.getenv('ENVIRONMENT')`。部署时应显式设置该系统环境变量。

要改用 PostgreSQL，在对应的环境文件中配置：

```dotenv
ENVIRONMENT="dev"

SQL_DB_ENABLE=True
DATABASE_TYPE="postgres"
DATABASE_HOST="127.0.0.1"
DATABASE_PORT=5432
DATABASE_USER="fastapiadmin"
DATABASE_PASSWORD="替换为安全密码"
DATABASE_NAME="fastapiadmin"

# 可选连接池设置；未配置时使用代码默认值
POOL_SIZE=10
MAX_OVERFLOW=20
POOL_TIMEOUT=30
POOL_RECYCLE=1800
POOL_PRE_PING=True
POOL_USE_LIFO=True
DATABASE_ECHO=False
ECHO_POOL=False
```

配置模板位于 `backend/env/.env.dev.example` 和 `backend/env/.env.prod.example`。密码在构造 URL 前会经 `urllib.parse.quote_plus` 编码，因此包含 `@`、`:`、空格等特殊字符时可正常使用。

## 驱动与连接 URL

依赖在 `backend/pyproject.toml` 中定义：

| 使用场景 | SQLAlchemy URL | 驱动 |
| --- | --- | --- |
| 异步 Web 业务、初始化、Alembic | `postgresql+asyncpg://<user>:<password>@<host>:<port>/<database>` | `asyncpg` |
| 同步调度器存储 | `postgresql+psycopg://<user>:<password>@<host>:<port>/<database>` | `psycopg[binary]` |

这两个 URL 由 `Settings.ASYNC_DB_URI` 与 `Settings.DB_URI` 动态生成，不能直接以 `postgres://` 或无驱动名的 `postgresql://` 代替，否则可能无法匹配当前的异步/同步驱动。

## 引擎和连接池

`app/core/database.py` 在模块导入时创建两套全局对象：

```python
engine, db_session = create_engine_and_session(settings.DB_URI)
async_engine, async_db_session = create_async_engine_and_session(settings.ASYNC_DB_URI)
```

PostgreSQL 的异步引擎调用 `create_async_engine`，并启用下列选项：

| 配置项 | 默认值 | 作用 |
| --- | ---: | --- |
| `POOL_SIZE` | 10 | 常驻连接数 |
| `MAX_OVERFLOW` | 20 | 高峰期额外允许创建的连接数 |
| `POOL_TIMEOUT` | 30 秒 | 等待可用连接的最长时间 |
| `POOL_RECYCLE` | 1800 秒 | 连接复用超过该时间后回收重建 |
| `POOL_PRE_PING` | `True` | 取出连接前探活，避免复用失效连接 |
| `POOL_USE_LIFO` | `True` | 优先复用最近归还的连接 |
| `DATABASE_ECHO` / `ECHO_POOL` | `False` | 输出 SQL / 连接池日志；生产环境建议保持关闭 |
| `EXPIRE_ON_COMMIT` | `False` | 提交后 ORM 对象不自动过期 |

同步引擎使用 `create_engine`，当前只配置 `DATABASE_ECHO`、`POOL_PRE_PING`、`POOL_RECYCLE`。两套引擎分别维护连接池，数据库最大连接数需据此预留容量。

`SQL_DB_ENABLE=False` 时，创建任一引擎会抛出 `CustomException`，应用无法正常启动。

## 请求级会话与事务

`app/core/dependencies.py` 中的 `db_getter` 是 HTTP API 的标准数据库依赖：

```python
async def db_getter() -> AsyncGenerator[AsyncSession, None]:
    async with async_db_session() as session:
        async with session.begin():
            yield session
```

控制器通过 `Depends(db_getter)` 获取 `AsyncSession`。同一请求内共享同一会话和事务：请求成功完成时提交；发生异常时由 `session.begin()` 回滚；离开外层 `async with` 后关闭会话并将连接归还连接池。

`CRUDBase` 的常规 `create`、`update` 等方法只执行 `flush` / `refresh`，不自行开启事务，由该请求级依赖统一提交。初始化、操作日志后台任务等不在请求依赖范围的操作，会显式使用 `async with async_db_session()` 和 `async with session.begin()` 建立独立事务。

## 启动、关闭与初始化

应用生命周期定义于 `app/init_app.py`：

1. 启动时，`InitializeData().init_db()` 调用 `create_tables()`，通过 `MappedBase.metadata.create_all` 创建缺失表；随后在独立异步事务中写入空表的种子数据。
2. 运行期间，FastAPI 路由依赖从 `async_db_session` 获取请求级会话。
3. 关闭时，执行 `await async_engine.dispose()`，释放异步引擎的连接池。

`create_all` 适用于补齐不存在的表，但不会替代结构版本管理；已有生产库的字段、索引或约束变更应使用 Alembic。

## Alembic 迁移

`app/alembic/env.py` 将 `settings.ASYNC_DB_URI` 写入 Alembic 配置，并以 `create_async_engine(..., poolclass=NullPool)` 运行在线迁移，因此迁移也通过 `asyncpg` 访问 PostgreSQL，且不复用应用运行时的连接池。

在 `backend/` 目录执行迁移命令：

```bash
# 生成迁移（先审查生成的版本文件）
uv run alembic revision --autogenerate -m "描述本次结构变更"

# 将数据库升级到最新版本
uv run alembic upgrade head
```

执行前须确保当前 shell 的 `ENVIRONMENT` 与目标环境一致，且相应 `.env.<环境名>` 中的 PostgreSQL 参数已正确配置。不要在生产环境仅依赖应用启动时的 `create_all` 来发布结构变更。

## 相关代码位置

| 职责 | 文件 |
| --- | --- |
| 配置、URL 生成 | `backend/app/config/setting.py` |
| 同步/异步引擎与会话工厂 | `backend/app/core/database.py` |
| HTTP 请求会话和事务 | `backend/app/core/dependencies.py` |
| 启动初始化与关闭释放 | `backend/app/init_app.py` |
| 表创建和种子数据 | `backend/app/scripts/initialize.py` |
| Alembic 异步迁移环境 | `backend/app/alembic/env.py` |
| 调度器同步数据库存储 | `backend/app/core/ap_scheduler.py` |
