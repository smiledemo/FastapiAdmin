
# 默认分块
from typing import Any

from app.core.logger import logger

# 默认分块类型
DEFAULT_CHUNK_PRESET_ID = "general"

# 分块类型字典
CHUNK_PRESETS: dict[str, dict[str, str]] = {
    "general": {
        "label": "General",
        "description": "通用分块：按分隔符和长度切分，适合大多数普通文档。",
    },
    "qa": {
        "label": "QA",
        "description": "问答分块：优先抽取问题-回答结构，适合 FAQ、题库、问答手册。",
    },
    "book": {
        "label": "Book",
        "description": "书籍分块：强化章节标题识别并做层级合并，适合教材、手册、长章节文档。",
    },
    "laws": {
        "label": "Laws",
        "description": "法规分块：按法条层级组织与合并，适合法律法规、制度规范类文本。",
    },
    "semantic": {
        "label": "Semantic",
        "description": "语义分块：利用嵌入和聚类算法进行语义切分，并自动增强标题上下文。",
    },
    "separator": {
        "label": "Separator",
        "description": "严格分隔：命中分隔符即切分，仅超长片段内部继续按长度切分。",
    },
}

# 分块类型集合
CHUNK_PRESET_IDS = set(CHUNK_PRESETS)

GENERAL_INTERNAL_PARSER_ID = "naive"

def ensure_chunk_defaults_in_additidional_params(additidional_params: dict[str, Any] | None) -> dict[str, Any]:
    # 避免None
    params = dict(additidional_params or {})
    params["chunk_preset_id"] = normalize_chunk_preset_id(params.get('chunk_preset_id'))

    if "chunk_parser_config" in params and not isinstance(params.get("chunk_parser_config"), dict):
        logger.warning(f"Invalid chunk_parser_config in additional_params: {params.get("chunk_parser_config")}, fallback to empty dict")
        params["chunk_preset_id"] = {}
    
    return params


def normalize_chunk_preset_id(value: str | None) -> str:
    if not value:
        return DEFAULT_CHUNK_PRESET_ID
    
    normalized = str(value).strip().lower()

    if normalized == GENERAL_INTERNAL_PARSER_ID:
        return DEFAULT_CHUNK_PRESET_ID
    
    if normalized in CHUNK_PRESET_IDS:
        return normalized
    
    logger.warning(f"未知的 chunk_preset_id : {value}, 回退为默认类型general")
    
    return DEFAULT_CHUNK_PRESET_ID

def ensure_chunk_defaults_in_additional_params(additional_params: dict[str, Any] | None) -> dict[str, Any]:
    params = dict(additional_params or {})
    params["chunk_preset_id"] = normalize_chunk_preset_id(params.get("chunk_preset_id"))

    if "chunk_parser_config" in params and not isinstance(params.get("chunk_parser_config"), dict):
        logger.warning("Invalid chunk_parser_config in additional_params, fallback to empty dict")
        params["chunk_parser_config"] = {}

    return params