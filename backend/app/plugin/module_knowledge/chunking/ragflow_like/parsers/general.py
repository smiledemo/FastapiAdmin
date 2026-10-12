from __future__ import annotations

from typing import Any

from app.plugin.module_knowledge.chunking.ragflow_like import nlp


GENERAL_HARD_LIMIT_RATIO = 1.5


def _unescape_delimiter(delimiter: str) -> str:
    return delimiter.replace("\\n", "\n").replace("\\r", "\r").replace("\\t", "\t").replace("\\\\", "\\")


def _iter_sections(markdown_content: str, delimiter: str) -> list[tuple[str, str]]:
    """
        定义内部函数：按分隔符把 Markdown 内容粗切成若干 section。
        参数：
          markdown_content: 待切分的 Markdown 原文
          delimiter: 切分用的分隔符
        返回值：
          list[tuple[str, str]]，每个元素是 (文本块, 空字符串)
    """

    # 初始化结果列表，元素类型为 (str, str)
    sections: list[tuple[str, str]] = []
    text = markdown_content or ""

    # 判断是否走“自定义分隔符切分”分支：
    # 1. delimiter 必须非空；
    # 2. delimiter 不能是普通换行符 "\n" 或 "\r\n"；
    # 3. delimiter 中不能包含反引号 `。
    if delimiter and delimiter not in {"\n", "\r\n"} and "`" not in delimiter:
        # 按自定义分隔符切分文本
        for part in text.split(delimiter):
            block = part.strip()
            if block:
                sections.append((block, ""))
    else:
        # 按行切分：
        for line in text.splitlines():
            block = line.strip()
            if not block:
                continue
            sections.append((block, ""))

    # 兜底逻辑：如果前面没有切出任何 section，但原文确实有非空白内容，
    # 就把整段文本作为一个 section 追加进去
    if not sections and text.strip():
        sections.append((text.strip(), ""))

    return sections


def _ensure_chunk_token_limit(chunks: list[str], chunk_token_num: int) -> list[str]:
    """对输出 chunk 做 token 上限保护：默认 512 token 时允许到 768 再硬切。"""
    max_tokens = int(chunk_token_num or 0)
    if max_tokens <= 0:
        return [c.strip() for c in chunks if c and c.strip()]

    hard_limit = max(max_tokens, int(max_tokens * GENERAL_HARD_LIMIT_RATIO))
    protected: list[str] = []
    for chunk in chunks:
        cleaned = (chunk or "").strip()
        if not cleaned:
            continue
        if nlp.count_tokens(cleaned) <= max_tokens:
            protected.append(cleaned)
        else:
            protected.extend(nlp.hard_split_by_token_limit(cleaned, max_tokens, hard_limit_token_num=hard_limit))
    return protected


def chunk_markdown(markdown_content: str, parser_config: dict[str, Any] | None = None) -> list[str]:
    parser_config = parser_config or {}

    # _unescape_delimiter 把分隔符等还原成真实控制字符
    delimiter = _unescape_delimiter(str(parser_config.get("delimiter", "\n") or "\n"))
    # 每个分块的最大 token 数
    chunk_token_num = int(parser_config.get("chunk_token_num", 512) or 512)
    # 相邻分块之间的重叠百分比
    overlapped_percent = int(parser_config.get("overlapped_percent", 0) or 0)
    # 调用 _iter_sections，把 markdown_content 按 delimiter 切分成多个 section。
    # 返回值类型是 list[tuple[str, str]]，这里每个元素形如 (文本块, "")。
    sections = _iter_sections(markdown_content, delimiter)
    chunks = nlp.naive_merge(
        sections,
        chunk_token_num=chunk_token_num,
        delimiter=delimiter,
        overlapped_percent=overlapped_percent,
    )
    return _ensure_chunk_token_limit(chunks, chunk_token_num)
