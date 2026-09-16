"""
pdf_parser.py —— PyMuPDF 解析器（任务 3 步骤 1：pdf 用 PyMuPDF，替代 PyPDF2）。

- 按页提取文本块，保留阅读顺序
- 去除页眉/页脚（顶部/底部边距区 + 页码规则）
- 去除水印（低亮度浅灰文本块）
- 按字号推断标题层级，构建章节路径
"""
from __future__ import annotations

import os
import re
from typing import List, Optional, Tuple

import fitz  # PyMuPDF

from .base import Parser, ParsedDoc, ParsedSection, clean_text, is_header_footer, looks_like_scanned

_TOP_MARGIN = 46    # 页眉判定边距（pt）
_BOTTOM_MARGIN = 46  # 页脚判定边距（pt）
_HEAD_RATIO = 1.2   # 标题字号相对正文的放大倍数


def _luminance(color_int: int) -> float:
    """PyMuPDF color 为 0xRRGGBB int，返回亮度 0~1。"""
    r = (color_int >> 16) & 0xFF
    g = (color_int >> 8) & 0xFF
    b = color_int & 0xFF
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255.0


def _in_any_table(bbox, tables, ratio: float = 0.5) -> bool:
    """文本块是否落在任一表格区域内（重叠面积占比 > ratio）。"""
    x0, y0, x1, y1 = bbox
    area = max((x1 - x0) * (y1 - y0), 1.0)
    for tb in tables:
        tx0, ty0, tx1, ty1 = tb
        ix0, iy0 = max(x0, tx0), max(y0, ty0)
        ix1, iy1 = min(x1, tx1), min(y1, ty1)
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        if (ix1 - ix0) * (iy1 - iy0) / area > ratio:
            return True
    return False


class PdfParser(Parser):
    def parse(self, path: str) -> ParsedDoc:
        name = os.path.basename(path)
        doc = fitz.open(path)
        raw_parts: List[str] = []
        page_blocks: List[List[dict]] = []  # 每页清洗后的文本块

        for page in doc:
            h = page.rect.height
            # 表格抽取：整行转 | 分隔文本（避免单元格被拆成独立块，症状/原因分离）
            table_rows: List[str] = []
            table_bboxes: List[tuple] = []
            try:
                for tb in (page.find_tables() or []):
                    table_bboxes.append(tuple(tb.bbox))
                    for row in (tb.extract() or []):
                        cells = [(c or "").strip().replace("\n", " ") for c in row]
                        if any(cells):
                            table_rows.append("| " + " | ".join(cells) + " |")
            except Exception:
                table_rows, table_bboxes = [], []

            blocks_dict = page.get_text("dict").get("blocks", [])
            kept: List[dict] = []
            for b in blocks_dict:
                if b.get("type") != 0:  # 非文本块跳过
                    continue
                txt = "".join(sp.get("text", "") for ln in b.get("lines", []) for sp in ln.get("spans", []))
                txt = txt.strip()
                if not txt:
                    continue
                y0, y1 = b["bbox"][1], b["bbox"][3]
                # 页眉/页脚：边距区 或 页码规则
                if y0 < _TOP_MARGIN or y1 > h - _BOTTOM_MARGIN or is_header_footer(txt):
                    continue
                # 落在表格区域内的文本块跳过（表格已整行抽取，避免重复入库）
                if table_bboxes and _in_any_table(b["bbox"], table_bboxes):
                    continue
                # 水印：整块平均亮度过高（浅灰/白）视为装饰层
                spans = [sp for ln in b.get("lines", []) for sp in ln.get("spans", [])]
                if spans:
                    lum = sum(_luminance(sp.get("color", 0)) for sp in spans) / len(spans)
                    sizes = [sp.get("size", 10) for sp in spans]
                    if lum > 0.85 and max(sizes) < 14:  # 浅色小字，多半是水印
                        continue
                kept.append({"text": txt, "size": max(sizes) if sizes else 10})
            # 表格行并入本页文本流（后续由 splitter 按表格行整行成块）
            for tr in table_rows:
                kept.append({"text": tr, "size": 10.0})
            page_blocks.append(kept)
            raw_parts.append("\n".join(b["text"] for b in kept))
        doc.close()

        raw = "\n".join(raw_parts)
        pdoc = ParsedDoc(file_path=path, file_type="pdf", file_name=name,
                         raw_text=raw, file_hash=self.sha256_of(path))
        pdoc.is_scanned = looks_like_scanned(pdoc)
        if pdoc.is_scanned:
            pdoc.warnings.append("疑似无文本层（扫描件），已跳过内容解析")
            return pdoc

        sections = self._split(page_blocks)
        # 回填 char 偏移
        cursor = 0
        for sec in sections:
            idx = raw.find(sec.text, cursor)
            if idx < 0:
                idx = cursor
            sec.char_start = idx
            sec.char_end = idx + len(sec.text)
            cursor = sec.char_end
        pdoc.sections = sections
        return pdoc

    def _split(self, page_blocks: List[List[dict]]) -> List[ParsedSection]:
        # 估计正文字号：取众数（出现最多的字号），比中位数更抗标题/混排干扰
        all_sizes: List[float] = [b["size"] for pb in page_blocks for b in pb]
        if not all_sizes:
            body = 10.5
        else:
            from collections import Counter
            cnt = Counter(round(s, 1) for s in all_sizes)
            body = cnt.most_common(1)[0][0]

        sections: List[ParsedSection] = []
        stack: List[tuple] = []      # (level, title) 祖先链（不含当前节标题）
        cur: Optional[tuple] = None  # (level, title) 当前节标题
        cur_body: List[str] = []

        def flush():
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

        for pb in page_blocks:
            for blk in pb:
                txt, size = blk["text"], blk["size"]
                r = size / body if body else 0.0
                diff = size - body
                # 标题判据：相对正文 ≥1.12 倍 或 绝对差 ≥0.9pt（兼容字号差很小的语料）
                is_heading = (
                    (r >= 1.12 or diff >= 0.9)
                    and len(txt) <= 40
                    and "|" not in txt          # 表格行不做标题
                    and not txt.endswith(("。", "；", "，", ".", "!", "？", "："))
                )
                if not is_heading:
                    if cur is None:
                        cur = (1, "概述")
                    cur_body.append(txt)
                    continue
                # 文档级标题（远大于正文，通常位于开头，等价 doc 名）：不建节
                if size >= body * 1.55 and len(txt) <= 24:
                    flush()
                    stack.clear()
                    cur = None
                    cur_body = []
                    continue
                # 层级：≥1.30 倍为 H1，其余标题为 H2
                lv = 1 if r >= 1.30 else 2
                prev = cur
                flush()
                if prev is not None and lv > prev[0]:
                    stack.append(prev)
                while stack and stack[-1][0] >= lv:
                    stack.pop()
                cur = (lv, txt)
                cur_body = []
        flush()

        if not sections:
            text = clean_text("\n".join(b["text"] for pb in page_blocks for b in pb))
            if text:
                sections.append(ParsedSection(section_path=["全文"], level=1, text=text))
        return sections
