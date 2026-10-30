"""统一的聊天、向量与重排模型入口。"""

__all__ = ["select_model", "select_embedding_model", "get_embedding_model_info_by_id", "get_reranker"]


def __getattr__(name: str):
    """按需加载模型入口，避免导入包时加载全部协议依赖。"""
    if name == "select_model":
        from app.models.chat import select_model

        return select_model
    if name in {"select_embedding_model", "get_embedding_model_info_by_id"}:
        from app.models.embed import get_embedding_model_info_by_id, select_embedding_model

        return {
            "select_embedding_model": select_embedding_model,
            "get_embedding_model_info_by_id": get_embedding_model_info_by_id,
        }[name]
    if name == "get_reranker":
        from app.models.rerank import get_reranker

        return get_reranker
    raise AttributeError(f"module 'app.models' has no attribute {name!r}")


def __dir__():
    """列出公开模型入口。"""
    return sorted(set(globals()) | set(__all__))
