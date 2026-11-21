"""管理知识库执行器，元数据和访问权限仍由项目服务负责。"""

import threading
from pathlib import Path

from app.plugin.module_agents.agent.user import AgentUser
from app.plugin.module_knowledge.base import KnowledgeBase
from app.plugin.module_knowledge.factory import KnowledgeBaseFactory


class KnowledgeBaseManager:
    """按类型复用执行器，并提供 Agent 知识库运行接口。"""

    def __init__(self, work_dir: str):
        self.work_dir = work_dir
        self.kb_instances: dict[str, KnowledgeBase] = {}
        self._instance_lock = threading.Lock()

    def get_instance(self, kb_type: str = "milvus") -> KnowledgeBase:
        """串行创建执行器；向量连接由执行器按需建立。"""
        with self._instance_lock:
            if kb_type not in self.kb_instances:
                self.kb_instances[kb_type] = KnowledgeBaseFactory.create(
                    kb_type, str(Path(self.work_dir) / f"{kb_type}_data")
                )
            return self.kb_instances[kb_type]

    async def get_kb_config(self, kb_id: str):
        """读取项目维护的最新知识库配置。"""
        from app.plugin.module_knowledge.knowledge_base.service import KnowledgeBasesService
        return await KnowledgeBasesService.get_kb_config(kb_id)

    async def get_kb_executor(self, kb_id: str) -> KnowledgeBase:
        """根据知识库配置选择执行器。"""
        config = await self.get_kb_config(kb_id)
        return self.get_instance(config.kb_type)

    async def get_databases_by_user(self, user: AgentUser):
        """复用项目的租户与共享权限查询。"""
        from app.plugin.module_knowledge.knowledge_base.service import KnowledgeBasesService
        return await KnowledgeBasesService.get_databases_by_uid(user.uid)

    def database_type_supports_documents(self, kb_type: str | None) -> bool:
        """查询已注册类型的文档能力。"""
        return KnowledgeBaseFactory.is_type_supported(kb_type or "milvus") and bool(
            KnowledgeBaseFactory.get_kb_class(kb_type or "milvus").supports_documents
        )

    async def retrieve(self, kb_id: str, query: str, **options):
        """加载最新配置，执行检索并统一结果格式。"""
        config = await self.get_kb_config(kb_id)
        executor = self.get_instance(config.kb_type)
        results = await executor.aquery(query, kb_id, config=config, agent_call=True, **options)
        return executor.build_search_output(kb_id, results)

    async def open_document(self, kb_id: str, file_id: str, **options):
        """按行窗口读取知识库文档。"""
        executor = await self.get_kb_executor(kb_id)
        return {"kb_id": kb_id, "file_id": file_id,
                **await executor.open_file_content(kb_id, file_id, **options)}

    async def find_in_document(self, kb_id: str, file_id: str, patterns: list[str], **options):
        """在知识库文档中定位文本。"""
        executor = await self.get_kb_executor(kb_id)
        return {"kb_id": kb_id, "file_id": file_id,
                **await executor.find_file_content(kb_id, file_id, patterns, **options)}

    async def get_file_download(self, kb_id: str, file_id: str, variant: str = "original"):
        """读取知识库文件下载内容。"""
        executor = await self.get_kb_executor(kb_id)
        return await executor.get_file_download(kb_id, file_id, variant)

    async def search_document_files(
        self, knowledge_bases: list[dict], *, query: str | None = None,
        offset: int = 0, limit: int = 300, status: str | None = None,
        include_is_folder: bool = False, include_parent_id: bool = False,
    ) -> dict:
        """在调用方已授权的知识库集合中按文件名搜索并分页。"""
        from app.plugin.module_knowledge.knowledge_file.crud import KnowledgeFilesMapper

        return await KnowledgeFilesMapper().search_document_files(
            knowledge_bases, query=query, offset=offset, limit=limit, status=status,
            include_is_folder=include_is_folder, include_parent_id=include_parent_id,
        )
