# Milvus 知识库实现中调用 ModelsManagerCRUD 查询数据库数据指南

## 背景

在 `milvus.py` 的 `_retrieval_config_options()` 函数中，第 202-206 行存在未完成的代码，需要在 `options_provider == "rerank_models"` 时查询数据库获取重排序模型列表。这需要调用 `ModelsManagerCRUD` 来查询 `model_provider_models` 表中的 rerank 类型模型。

当前未完成的代码片段（第 202-206 行）：

```python
if options_provider == "rerank_models":
    # 查询重排模型
    option["options"] = [
        {} for info in 
    ]
```

## 核心问题

`_retrieval_config_options()` 是一个**普通函数**（非 async），而 `ModelsManagerCRUD` 的所有查询方法都是 **async** 的。同时，`ModelsManagerCRUD` 需要 `AuthSchema` 参数来获取数据库会话。因此需要解决以下两个问题：

1. **异步调用问题**：普通函数中无法直接 `await` 异步方法
2. **AuthSchema 获取问题**：`_retrieval_config_options()` 没有认证上下文

## 解决方案

### 方案一：将 _retrieval_config_options 改为 async 函数，由 get_query_params_config 传入 auth

这是最推荐的方案，符合项目现有的架构模式。

#### 1. 修改函数签名

将 `_retrieval_config_options()` 改为异步函数，并接收 `auth` 参数：

```python
async def _retrieval_config_options(auth: AuthSchema) -> list[dict[str, Any]]:
    """检索默认参数设置"""
    options = []
    for config_field in fields(MilvusRetrievalConfig):
        metadata = dict(config_field.metadata)
        options_provider = metadata.pop("options_provider", None)
        default = None if config_field.default is MISSING else config_field.default
        option = {
            "key": config_field.name,
            "default": default,
            **metadata,
        }
        if options_provider == "rerank_models":
            # 查询重排模型
            from app.plugin.module_model_provider.model_provider.crud import ModelsManagerCRUD
            models_result = await ModelsManagerCRUD(auth).get_list(
                search={"model_type": "rerank"}
            )
            option["options"] = [
                {
                    "value": f"{info.model_provider_id}:{info.model_id}",
                    "label": info.display_name or info.model_id,
                    "description": f"重排序模型 - {info.model_type}"
                }
                for info in models_result
            ]
        options.append(option)
    return options
```

#### 2. 修改 MilvusKB.get_query_params_config 方法

将 `get_query_params_config` 也改为异步方法，并接收 `auth` 参数：

```python
async def get_query_params_config(self, kb_id: str, auth: AuthSchema, **kwargs) -> dict:
    """获取 Milvus 知识库的查询参数配置"""
    return {"type": "milvus", "options": await _retrieval_config_options(auth)}
```

#### 3. 修改 KnowledgeBase 基类

将基类的 `get_query_params_config` 也改为异步方法，增加 `auth` 参数：

```python
# base.py
@abstractmethod
async def get_query_params_config(self, kb_id: str, auth: AuthSchema, **kwargs) -> dict:
    pass
```

#### 4. 在 Service/Controller 层调用时传入 auth

在知识库 Service 层调用时传入 `auth`：

```python
# knowledge_base/service.py 中新增方法
@classmethod
async def get_query_params_config_service(cls, auth: AuthSchema, kb_id: str, kb_type: str) -> dict:
    """获取知识库查询参数配置"""
    kb_instance = KB_TYPES.get(kb_type)
    if not kb_instance:
        raise CustomException(msg="不支持的知识库类型")
    return await kb_instance.get_query_params_config(kb_id=kb_id, auth=auth)
```

### 方案二：不修改函数为 async，在 Service 层单独查询并传入结果

如果不想改变基类接口，可以在 Service 层先查询 rerank 模型，然后将结果作为参数传入。

#### 1. 修改 _retrieval_config_options 接收预查询的结果

```python
def _retrieval_config_options(rerank_models: list[dict] | None = None) -> list[dict[str, Any]]:
    """检索默认参数设置"""
    options = []
    for config_field in fields(MilvusRetrievalConfig):
        metadata = dict(config_field.metadata)
        options_provider = metadata.pop("options_provider", None)
        default = None if config_field.default is MISSING else config_field.default
        option = {
            "key": config_field.name,
            "default": default,
            **metadata,
        }
        if options_provider == "rerank_models":
            option["options"] = rerank_models or []
        options.append(option)
    return options
```

#### 2. 在 Service 层先查询 rerank 模型

```python
# knowledge_base/service.py
from app.plugin.module_model_provider.model_provider.crud import ModelsManagerCRUD

@classmethod
async def get_query_params_config_service(cls, auth: AuthSchema, kb_id: str, kb_type: str) -> dict:
    """获取知识库查询参数配置"""
    kb_instance = KB_TYPES.get(kb_type)
    if not kb_instance:
        raise CustomException(msg="不支持的知识库类型")

    # 先查询 rerank 模型列表
    models_result = await ModelsManagerCRUD(auth).get_list(
        search={"model_type": "rerank"}
    )
    rerank_models = [
        {
            "value": f"{info.model_provider_id}:{info.model_id}",
            "label": info.display_name or info.model_id,
            "description": f"重排序模型 - {info.model_type}"
        }
        for info in models_result
    ]

    return kb_instance.get_query_params_config(kb_id=kb_id, rerank_models=rerank_models)
```

#### 3. 修改 MilvusKB.get_query_params_config 接收额外参数

```python
def get_query_params_config(self, kb_id: str, **kwargs) -> dict:
    """获取 Milvus 知识库的查询参数配置"""
    rerank_models = kwargs.get("rerank_models")
    return {"type": "milvus", "options": _retrieval_config_options(rerank_models=rerank_models)}
```

## ModelsManagerCRUD 详细用法参考

### 导入路径

```python
from app.plugin.module_model_provider.model_provider.crud import ModelsManagerCRUD
```

### 初始化

`ModelsManagerCRUD` 需要传入 `AuthSchema` 实例，`AuthSchema` 中包含数据库会话 (`db: AsyncSession`)、用户信息 (`user`)、租户ID (`tenant_id`) 等上下文信息。

```python
crud = ModelsManagerCRUD(auth)
```

`AuthSchema` 通常通过 FastAPI 依赖注入在 Controller 层获取：

```python
from app.api.v1.module_system.auth.schema import AuthSchema
from app.core.dependencies import AuthPermission

# Controller 层
auth: AuthSchema = Depends(AuthPermission(["some:permission"]))
```

### 常用查询方法

所有方法均为 **async**，需要用 `await` 调用。

#### 1. 按条件查单条记录 — `get()`

```python
# 查询 embedding 模型（项目中已有示例，knowledge_base/service.py 第 127 行）
model_provider_id, model_id = "provider1:model1".split(':', maxsplit=1)
info = await ModelsManagerCRUD(auth).get(model_provider_id=model_provider_id, model_id=model_id)
if info:
    print(info.model_type)       # "embedding"
    print(info.display_name)     # 显示名称
    print(info.dimension)        # 维度

# 按主键查单条
obj = await ModelsManagerCRUD(auth).get(id=1)

# 查不到返回 None
obj = await ModelsManagerCRUD(auth).get(model_id="non_existent")
# obj is None
```

参数说明：
- `preload`: 预加载关系列表，如 `preload=["created_by"]`
- `**kwargs`: 字段名=值的精确匹配条件，如 `model_type="rerank"`, `model_provider_id="xxx"`

#### 2. 列表查询 — `get_list()` / `list()`

```python
# 查询所有 rerank 类型的模型（最常用的方式）
models_result = await ModelsManagerCRUD(auth).get_list(
    search={"model_type": "rerank"}
)

# 支持模糊查询
models_result = await ModelsManagerCRUD(auth).get_list(
    search={"display_name": ("like", "BGE")}
)

# 支持排序
models_result = await ModelsManagerCRUD(auth).get_list(
    search={"model_type": "rerank"},
    order_by=[{"display_name": "asc"}]
)

# 预加载关联关系
models_result = await ModelsManagerCRUD(auth).get_list(
    search={"model_type": "rerank"},
    preload=["created_by"]
)
```

参数说明：
- `search`: dict，支持精确匹配和元组语法（如 `("like", "xxx")`, `("in", [1,2,3])`, `("between", [a, b])` 等）
- `order_by`: list[dict]，如 `[{"id": "asc"}, {"name": "desc"}]`
- `preload`: list[str]，预加载关系属性名

#### 3. 分页查询 — `page()`

```python
result = await ModelsManagerCRUD(auth).page(
    offset=0,
    limit=10,
    search={"model_type": "rerank"},
    order_by=[{"id": "asc"}],
    out_schema=ModelsManagerOutSchema  # 可选，传入后返回 dict 而非 ORM 对象
)
# result 是 PageResultSchema，包含:
# result.items   - 数据列表
# result.total   - 总记录数
# result.page_no - 当前页码
# result.page_size - 每页数量
# result.has_next - 是否有下一页
```

#### 4. 判断是否存在 — `exists()`

```python
exists = await ModelsManagerCRUD(auth).exists(model_type="rerank")
# exists is True or False
```

#### 5. 统计数量 — `count()`

```python
count = await ModelsManagerCRUD(auth).count(model_type="rerank")
# count is int
```

### search 字典支持的查询语法

| 语法 | 示例 | 说明 |
|------|------|------|
| 精确匹配 | `{"model_type": "rerank"}` | 等值匹配 |
| 模糊匹配 | `{"display_name": ("like", "BGE")}` | LIKE 查询 |
| IN 查询 | `{"model_type": ("in", ["rerank", "embedding"])}` | IN 集合查询 |
| 范围查询 | `{"dimension": ("between", [128, 4096])}` | BETWEEN 范围 |
| 不等于 | `{"model_type": ("!=", "chat")}` | 排除某值 |
| 大于/小于 | `{"dimension": (">", 768)}` | 数值比较 |
| NULL 判断 | `{"dimension": ("None", None)}` | IS NULL |
| 非 NULL | `{"dimension": ("not None", None)}` | IS NOT NULL |

### 数据库表结构（model_provider_models）

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | Integer | 主键ID（自增） |
| `uuid` | String(64) | UUID全局唯一标识 |
| `model_id` | String(100) | 模型配置稳定表示（唯一） |
| `model_provider_id` | String(200) | 模型供应商id |
| `display_name` | String(100) | 模型展示名称 |
| `model_type` | String(50) | 模型类型（chat/embedding/rerank） |
| `protocol_override` | String(100) | 协议覆盖 |
| `base_url_override` | String(100) | base url 覆盖 |
| `dimension` | Integer | 维度 |
| `batch_size` | Integer | batch size |
| `is_deleted` | Boolean | 软删除标记 |
| `created_time` | DateTime | 创建时间 |
| `updated_time` | DateTime | 更新时间 |
| `tenant_id` | Integer | 租户ID |

**注意**：`get_list()` 等方法默认会过滤 `is_deleted=True` 的记录和租户隔离条件，无需手动处理。

### 项目中已有的调用示例

1. **knowledge_base/service.py 第 127 行** — 校验 embedding 模型：

```python
model_provider_id, model_id = data.embedding_model_spec.split(':', maxsplit=1)
info = await ModelsManagerCRUD(auth).get(model_provider_id=model_provider_id, model_id=model_id)
if not info or info.model_type != "embedding":
    raise CustomException(msg=f"不支持的 embedding 模型: {data.embedding_model_spec}")
```

2. **model_provider/service.py** — 分页查询模型列表：

```python
return await ModelsManagerCRUD(auth).page(
    offset=offset,
    limit=page_size,
    search=search.__dict__ if search else {},
    order_by=order_by or [{"id":"asc"}],
    out_schema=ModelsManagerOutSchema
)
```

3. **model_provider/service.py** — 按条件过滤列表：

```python
search = {"model_type": model_type}
models_result = await ModelsManagerCRUD(auth).list(search=search)
```

## milvus.py 中的具体实现建议

针对 `_retrieval_config_options()` 第 202-206 行的未完成代码，补全后的逻辑应为：

```python
if options_provider == "rerank_models":
    # 查询重排模型 — 需要异步调用 ModelsManagerCRUD
    from app.plugin.module_model_provider.model_provider.crud import ModelsManagerCRUD
    models_result = await ModelsManagerCRUD(auth).get_list(
        search={"model_type": "rerank"}
    )
    option["options"] = [
        {
            "value": f"{info.model_provider_id}:{info.model_id}",
            "label": info.display_name or info.model_id,
            "description": f"重排序模型 - {info.model_type}"
        }
        for info in models_result
    ]
```

**关键要点**：

- `value` 使用 `model_provider_id:model_id` 格式，与项目中 `embedding_model_spec` 的格式一致（如 `knowledge_base/service.py` 第 126 行的 `split(':', maxsplit=1)`）
- `label` 优先使用 `display_name`，为空时回退到 `model_id`
- 查询条件为 `{"model_type": "rerank"}`，只获取重排序类型的模型
- `get_list()` 返回的是 ORM 对象列表（`ModelsManagerModel` 实例），可以直接访问属性如 `.model_provider_id`, `.model_id`, `.display_name`

## 调用链总结

```
HTTP Request
  -> Controller (依赖注入获取 AuthSchema via AuthPermission)
    -> Service (传入 auth，调用 ModelsManagerCRUD(auth).method(...))
      -> CRUDBase (通过 auth.db 获取 AsyncSession 执行 SQLAlchemy 查询)
        -> 数据库表 model_provider_models
```

**核心模式**：`ModelsManagerCRUD` 是轻量级 CRUD 包装类，在需要时通过 `await ModelsManagerCRUD(auth).method(...)` 按需实例化调用，而非通过依赖注入容器管理。
