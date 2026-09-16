"""
scripts/parser —— 任务 3「文档解析与向量化入库」解析层（验证阶段脚本）

本包对齐《开发技术文档》§6.2 目录结构：
    core/parser/base.py       解析器抽象基类 + 清洗规则 + 扫描件检测
    core/parser/pdf_parser.py PyMuPDF
    core/parser/docx_parser.py python-docx（保留标题层级 + 表格）
    core/parser/text_parser.py md / txt 直读
    core/rag/splitter.py      父子分块

验证阶段放在 scripts/parser/，后续任务 6 直接平移到 backend/app/core/parser/ 即可。
"""

from .base import (
    ParsedDoc, ParsedSection, Parser, clean_text, looks_like_scanned,
)
from .pdf_parser import PdfParser
from .docx_parser import DocxParser
from .text_parser import TextParser
from .splitter import ParentChildSplitter, Chunk

__all__ = [
    "ParsedDoc", "ParsedSection", "Parser", "clean_text", "looks_like_scanned",
    "PdfParser", "DocxParser", "TextParser", "ParentChildSplitter", "Chunk",
]

# 格式 -> 解析器映射（任务 3 步骤 1：四格式解析器）
PARSERS = {
    "pdf": PdfParser,
    "docx": DocxParser,
    "md": TextParser,
    "txt": TextParser,
}


def get_parser(file_type: str) -> Parser:
    """按扩展名返回对应解析器实例。"""
    cls = PARSERS.get(file_type.lower())
    if cls is None:
        raise ValueError(f"不支持的文件类型: {file_type}")
    return cls()
