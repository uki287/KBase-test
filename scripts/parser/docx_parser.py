"""
docx_parser.py —— python-docx 解析器（任务 3 步骤 1：docx 保留标题层级）。

- 按 paragraph style（Heading 1/2/3 或字体大小）构建章节路径
- 表格转为 Markdown 文本并入所属章节（验收标准：含表格文档不丢关键行）
"""
from __future__ import annotations

import os
import re
from typing import List, Optional

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

from .base import Parser, ParsedDoc, ParsedSection, clean_text, looks_like_scanned

# 兼容英文 Heading N 与中文「标题 N」（python-docx 对中文模板返回「标题 1」样式名）
_STYLE_LV = re.compile(r"(?:Heading|标题)\s*(\d)", re.I)
_BODY_FONT = 10.5  # 正文默认字号，用于推断标题层级
_TITLE_LIKE = re.compile(r"(Title|标题|Document Title)", re.I)


class DocxParser(Parser):
    def parse(self, path: str) -> ParsedDoc:
        name = os.path.basename(path)
        docx = Document(path)
        # 抽取全文本（用于扫描件判定与偏移）
        raw_parts: List[str] = []
        for p in docx.paragraphs:
            raw_parts.append(p.text)
        for t in docx.tables:
            raw_parts.append(self._table_to_md(t))
        raw = "\n".join(raw_parts)
        doc = ParsedDoc(file_path=path, file_type="docx", file_name=name,
                        raw_text=raw, file_hash=self.sha256_of(path))
        doc.is_scanned = looks_like_scanned(doc)
        if doc.is_scanned:
            doc.warnings.append("疑似无文本层（扫描件），已跳过内容解析")
            return doc

        sections = self._split(docx)
        doc.sections = sections
        return doc

    def _split(self, docx: Document) -> List[ParsedSection]:
        sections: List[ParsedSection] = []
        stack: List[tuple] = []   # (level, title) 祖先链（不含当前节标题）
        cur: Optional[tuple] = None  # (level, title) 当前节标题
        cur_body: List[str] = []

        def flush():
            """把当前节收尾成 section。空正文节跳过（标题后无内容）。"""
            nonlocal cur, cur_body
            if cur is None:
                return
            text = clean_text("\n".join(cur_body)).strip()
            if text:
                path = [t for _, t in stack] + [cur[1]]
                sections.append(ParsedSection(
                    section_path=path,
                    level=(stack[-1][0] + 1 if stack else cur[0]),
                    text=text,
                ))
            cur = None
            cur_body = []

        def start_section(lv, title):
            """开启新节：先 flush 旧节；仅当新标题更深时，旧节标题才降级为祖先。"""
            nonlocal cur
            prev = cur
            flush()
            if prev is not None and lv > prev[0]:
                stack.append(prev)
            while stack and stack[-1][0] >= lv:
                stack.pop()
            cur = (lv, title)

        # 按文档 body 顺序遍历（段落与表格按真实位置交错），表格归入其所在节
        for child in docx.element.body.iterchildren():
            tag = child.tag
            if tag.endswith("}p"):
                para = Paragraph(child, docx)
                txt = para.text.strip()
                lv = self._level_of(para)
                if lv < 0:            # 文档 Title 级：跳过（等价 doc 名）
                    flush()
                    stack.clear()
                    cur = None
                    cur_body = []
                    continue
                if lv >= 1 and txt:
                    start_section(lv, txt)
                elif txt:
                    if cur is None:
                        cur = (1, "概述")
                    cur_body.append(txt)
            elif tag.endswith("}tbl"):
                table = Table(child, docx)
                md = self._table_to_md(table)
                if md:
                    if cur is None:
                        cur = (1, "概述")
                    cur_body.append(md)
        flush()

        if not sections:
            text = clean_text("\n".join(cur_body)).strip()
            if text:
                sections.append(ParsedSection(section_path=["全文"], level=1, text=text))
        return sections

    @staticmethod
    def _level_of(para) -> int:
        st = (para.style.name or "") if para.style else ""
        if _TITLE_LIKE.fullmatch(st.strip()):
            return -1  # 文档级标题，不建节
        m = _STYLE_LV.search(st)
        if m:
            return int(m.group(1))
        # 退而求其次：按字号推断
        try:
            sz = para.runs[0].font.size.pt if para.runs else None
        except Exception:
            sz = None
        if sz is None:
            return 0
        if sz >= 18:
            return 1
        if sz >= 15:
            return 2
        if sz >= 13:
            return 3
        return 0

    @staticmethod
    def _table_to_md(table: Table) -> str:
        rows = []
        for r in table.rows:
            cells = [c.text.strip().replace("\n", " ") for c in r.cells]
            rows.append("| " + " | ".join(cells) + " |")
        if not rows:
            return ""
        header = rows[0]
        sep = "| " + " | ".join(["---"] * (header.count("|") - 1)) + " |"
        return "\n".join([header, sep] + rows[1:])
