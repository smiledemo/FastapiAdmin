"""知识库执行器的统一运行时入口。"""

from app.config.path_conf import BASE_DIR
from app.plugin.module_knowledge.factory import KnowledgeBaseFactory
from app.plugin.module_knowledge.implementations.milvus import MilvusKB
from app.plugin.module_knowledge.manager import KnowledgeBaseManager

KnowledgeBaseFactory.register(MilvusKB)
knowledge_base = KnowledgeBaseManager(str(BASE_DIR / "saves" / "knowledge_base_data"))
