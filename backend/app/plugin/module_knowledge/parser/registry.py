"""文档处理器注册表和配置策略。"""

from importlib import import_module

# 解析器类型注册表：将配置中的处理器名称映射到具体的类
# 格式为: "处理器标识": ("模块路径", "类名")
PROCESSOR_TYPES = {
    # RapidOCR 解析器：基于 rapidocr 库的本地离线 OCR，轻量、开箱即用
    "rapid_ocr": ("app.plugin.module_knowledge.parser.rapid_ocr", "RapidOCRParser"),

    # MinerU 解析器：基于 MinerU 的本地文档解析，擅长复杂版面与公式表格
    "mineru_ocr": ("app.plugin.module_knowledge.parser.mineru", "MinerUParser"),

    # MinerU 官方版解析器：调用 MinerU 官方服务/接口进行解析
    # "mineru_official": ("yuxi.knowledge.parser.mineru_official", "MinerUOfficialParser"),

    # PP-StructureV3 解析器：PaddleOCR 的版面分析方案，支持版面/表格/公式识别
    # "pp_structure_v3_ocr": ("yuxi.knowledge.parser.pp_structure_v3", "PPStructureV3Parser"),

    # DeepSeek-OCR 解析器：基于 DeepSeek-OCR 模型的文档识别
    # "deepseek_ocr": ("yuxi.knowledge.parser.deepseek_ocr", "DeepSeekOCRParser"),

    # PaddleOCR-VL 1.6 解析器：通过 PaddleOCR 的 API 调用视觉语言模型解析
    # "paddleocr_vl_1_6": ("yuxi.knowledge.parser.paddleocr_api", "PaddleOCRVLParser"),

    # PaddleOCR PP-OCRv6 解析器：通过 API 调用 PP-OCRv6 进行通用文字识别
    # "paddleocr_pp_ocrv6": ("yuxi.knowledge.parser.paddleocr_api", "PaddleOCRPPOCRv6Parser"),
}


def get_parser_metadata(engine_id: str) -> dict[str, str | list[str]]:
    """从 parser 类读取并校验静态元数据。"""

    if engine_id not in PROCESSOR_TYPES:
        raise ValueError(f"不支持的 OCR 引擎: {engine_id}")
    module_path, class_name = PROCESSOR_TYPES[engine_id]
    processor_class = getattr(import_module(module_path), class_name)
    if processor_class.service_name != engine_id:
        raise ValueError(f"Parser service_name 不匹配: {engine_id} != {processor_class.service_name}")
    if not processor_class.display_name:
        raise ValueError(f"Parser display_name 未配置: {engine_id}")
    return {
        "service_name": processor_class.service_name,
        "display_name": processor_class.display_name,
        "supported_extensions": list(processor_class.supported_extensions),
    }
