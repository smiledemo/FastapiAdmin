from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .task_service import TaskContext

TaskHandler = Callable[["TaskContext"], Awaitable[object]]
TaskSuccessHandler = Callable[[object, object, object], Awaitable[None]]
TaskFailureHandler = Callable[[object, object, str], Awaitable[None]]


@dataclass(frozen=True)
class TaskDefinition:
    """描述可持久重建的任务 Handler。"""

    task_type: str
    module: str
    function: str
    success_function: str | None = None
    failure_function: str | None = None
    version: int = 1

    def load_handler(self) -> TaskHandler:
        return self._load(self.function, "handler")

    def load_success_handler(self) -> TaskSuccessHandler | None:
        return self._load(self.success_function, "success handler") if self.success_function is not None else None

    def load_failure_handler(self) -> TaskFailureHandler | None:
        return self._load(self.failure_function, "failure handler") if self.failure_function is not None else None

    def _load(self, function: str, label: str):
        """惰性加载并校验一个注册 Handler。"""
        handler = getattr(import_module(self.module), function)
        if not callable(handler):
            raise TypeError(f"Task {label} is not callable: {self.module}:{function}")
        return handler


# 任务注册表：把 task_type 映射到 TaskDefinition
# key = task_type（任务类型字符串）
# value = TaskDefinition（任务定义：模块路径 + 执行函数 + 成功/失败回调）
_TASK_DEFINITIONS = {
    definition.task_type: definition
    for definition in (
        # ─────────────────────────────────────────────
        # 知识库相关任务
        # 都指向同一个模块 app.ai_services.knowledge_task_service
        # ─────────────────────────────────────────────

        # 知识库文档摄入：把原始文件读入系统，做预处理
        # 执行函数 run_knowledge_ingest
        # 失败回调 fail_knowledge_file_task（知识文件类任务共用的失败处理）
        TaskDefinition(
            "knowledge_ingest",                          # 任务类型字符串
            "app.ai_services.knowledge_task_service",      # 执行函数所在模块
            "run_knowledge_ingest",                      # 执行函数名
            failure_function="fail_knowledge_file_task", # 失败回调函数名
        ),

        # 知识库文档解析：把原始内容解析成结构化文本（如 PDF → 文本块）
        # 执行函数 run_knowledge_parse
        # 失败回调同样复用 fail_knowledge_file_task
        TaskDefinition(
            "knowledge_parse",
            "app.ai_services.knowledge_task_service",
            "run_knowledge_parse",
            failure_function="fail_knowledge_file_task",
        ),

        # 知识库文档索引：把解析后的文本块写入向量库 / 全文索引
        # 执行函数 run_knowledge_index
        # 失败回调同样复用 fail_knowledge_file_task
        TaskDefinition(
            "knowledge_index",
            "app.ai_services.knowledge_task_service",
            "run_knowledge_index",
            failure_function="fail_knowledge_file_task",
        ),

        # 知识库图谱索引：把文本块抽成实体关系，写入知识图谱
        # 执行函数 run_knowledge_graph
        # 注意：这个任务没有 failure_function，失败时不做额外回调
        TaskDefinition(
            "knowledge_graph_index",
            "app.ai_services.knowledge_task_service",
            "run_knowledge_graph",
        ),

        # 知识库虚拟文件夹迁移：把旧的文件夹结构迁移到新结构
        # 执行函数 run_virtual_folder_migration
        # 无失败回调
        TaskDefinition(
            "knowledge_virtual_folder_migration",
            "app.ai_services.knowledge_task_service",
            "run_virtual_folder_migration",
        ),

        # ─────────────────────────────────────────────
        # 评估 / 数据集相关任务
        # 与评估接口共用 knowledge_eval.service
        # 都同时挂了 success_function 和 failure_function
        # ─────────────────────────────────────────────

        # 数据集生成：根据配置批量生成评测数据集
        # 执行函数 run_dataset_generation_task
        # 成功回调 finish_dataset_generation_task（写终态、更新业务表）
        # 失败回调 fail_dataset_generation_task（回滚、标记失败）
        TaskDefinition(
            "dataset_generation",
            "app.plugin.module_knowledge.knowledge_eval.service",
            "run_dataset_generation_task",
            success_function="finish_dataset_generation_task",
            failure_function="fail_dataset_generation_task",
        ),

        # RAG 评测：对 RAG 链路做端到端评测
        # 执行函数 run_rag_evaluation_task
        # 成功回调 finish_rag_evaluation_task
        # 失败回调 fail_rag_evaluation_task
        TaskDefinition(
            "rag_evaluation",
            "app.plugin.module_knowledge.knowledge_eval.service",
            "run_rag_evaluation_task",
            success_function="finish_rag_evaluation_task",
            failure_function="fail_rag_evaluation_task",
        ),
    )
}


def get_task_definition(task_type: str, handler_version: int = 1) -> TaskDefinition:
    """返回当前 shipping TaskDefinition，并拒绝未知类型或版本。"""
    definition = _TASK_DEFINITIONS.get(task_type)
    if definition is None:
        raise ValueError(f"Unknown task type: {task_type}")
    if definition.version != handler_version:
        raise ValueError(
            f"Unsupported handler version for {task_type}: {handler_version}; expected {definition.version}"
        )
    return definition


def get_failure_task_definition(task_type: str, handler_version: int) -> TaskDefinition:
    """只为迁移生成的 legacy v0 复用当前 failure hook。"""
    if handler_version == 0:
        return get_task_definition(task_type)
    return get_task_definition(task_type, handler_version)
