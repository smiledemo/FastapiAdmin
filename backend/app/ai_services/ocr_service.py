"""OCR 方法选择、运行时配置和健康检测。"""
from __future__ import annotations

import os
import asyncio

from typing import Any
from app.config.setting import settings
from app.config.app import config
from app.plugin.module_knowledge.parser.factory import DocumentProcessorFactory
from app.plugin.module_knowledge.parser.registry import PROCESSOR_TYPES, get_parser_metadata

def get_ocr_options() -> dict[str, Any]:

    return {
        "default_engine": config.default_ocr_engine,
        "engines": [{"engine_id": engine_id, **get_parser_metadata(engine_id)} for engine_id in PROCESSOR_TYPES],
    }

async def check_all_ocr_health() -> dict[str, Any]:
    """使用当前有效配置并行检查所有 OCR 方法。"""

    configured = []
    results = {}
    for engine_id in PROCESSOR_TYPES:
        try:
            kwargs = await _build_processor_kwargs(engine_id)
            configured.append((engine_id, kwargs))
        except Exception as exc:
            results[engine_id] = {"status": "error", "message": str(exc), "details": {}}

    async def check(engine_id: str, kwargs: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        try:
            result = await asyncio.to_thread(DocumentProcessorFactory.check_health, engine_id, **kwargs)
        except Exception as exc:
            result = {"status": "error", "message": str(exc), "details": {}}
        return engine_id, result

    checked = await asyncio.gather(*(check(engine_id, kwargs) for engine_id, kwargs in configured))
    results.update(checked)
    return results

async def _build_processor_kwargs(engine_id: str) -> dict[str, Any]:
    if engine_id == "mineru_ocr":
        server_url = os.getenv("MINERU_API_URI") or settings.DEFAULT_MINERU_SERVER_URL
        return {"server_url": server_url}
    # if engine_id == "mineru_official":
    #     opts = await mineru_official_api_opts.get(db)
    #     return {"api_key": opts["api_key"]} if opts["api_key"] else {}
    # if engine_id == "pp_structure_v3_ocr":
    #     opts = await pp_structure_v3_ocr_host_opts.get(db)
    #     return {"server_url": opts["server_url"]} if opts["server_url"] else {}
    # if engine_id == "deepseek_ocr":
    #     provider = await get_model_provider_by_id(db, "siliconflow-cn")
    #     api_key = resolve_api_key(provider) if provider and provider.is_enabled else None
    #     if not api_key:
    #         raise ValueError("siliconflow-cn 模型供应商凭证不可用")
    #     return {
    #         "api_key": api_key,
    #         "api_url": f"{provider.base_url.rstrip('/')}/chat/completions",
    #     }
    # if engine_id in {"paddleocr_vl_1_6", "paddleocr_pp_ocrv6"}:
    #     opts = await paddleocr_api_opts.get(db)
    #     return {key: value for key, value in opts.items() if value}
    return {}