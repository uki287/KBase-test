"""
text_parser.py —— md / txt 直读解析器（任务 3 步骤 1：txt/md 直接读取）。

md 按 '#' 标题层级切分章节；txt 按空行分段、以「疑似标题行」切分章节。
"""
from __future__ import annotations

import os
import re
from typing import List

from .base import Parser, ParsedDoc, ParsedSection, clean_text, looks_like_scanned

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_TITLEISH_RE = re.compile(r"^.{2,40}$")  # 短行，可能是标题


class TextParser(Parser):
    def parse(self, path: str) -> ParsedDoc:
        ext = path.rsplit(".", 1)[-1].lower()
        name = os.path.basename(path)
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            raw = f.read()
        doc = ParsedDoc(file_path=path, file_type=ext, file_name=name,
                        raw_text=raw, file_hash=self.sha256_of(path))
        doc.is_scanned = looks_like_scanned(doc)
        if doc.is_scanned:
            doc.warnings.append("疑似无文本层（扫描件），已跳过内容解析")
            return doc

        sections = self._split(raw, ext)
        # 回填全局 char 偏移
        cursor = 0
        for sec in sections:
            idx = raw.find(sec.text, cursor)
            if idx < 0:
                idx = cursor
            sec.char_start = idx
            sec.char_end = idx + len(sec.text)
            cursor = sec.char_end
        doc.sections = sections
        return doc

    def _split(self, raw: str, ext: str) -> List[ParsedSection]:
        text = clean_text(raw)
        if ext == "md":
            return self._split_md(text)
        return self._split_txt(text)

    @staticmethod
    def _split_md(text: str) -> List[ParsedSection]:
        """Markdown 切分：标题栈【只保留祖先】。

        旧实现把「当前标题」也压入栈、flush 时又追加一次，导致
        ① section_path 末段必然重复；② 同级标题不弹出 → 路径无限累积。
        """
        sections: List[ParsedSection] = []
        stack: List[tuple] = []      # (level, title) 祖先链（不含当前节标题）
        cur: Optional[tuple] = None  # (level, title) 当前节标题
        cur_body: List[str] = []
        lines = text.split("\n")

        def flush():
            nonlocal cur, cur_body
            if cur is None and not cur_body:
                return
            body = "\n".join(cur_body).strip()
            sections.append(ParsedSection(
                section_path=[t for _, t in stack] + ([cur[1]] if cur else ["前言"]),
                level=(stack[-1][0] + 1 if stack else (cur[0] if cur else 1)),
                text=body,
            ))
            cur = None
            cur_body = []

        def start_section(lv: int, title: str):
            nonlocal cur
            prev = cur
            flush()
            if prev is not None and lv > prev[0]:   # 更深 → 旧节降级为祖先
                stack.append(prev)
            while stack and stack[-1][0] >= lv:     # 同级/更浅 → 祖先出栈
                stack.pop()
            cur = (lv, title)

        for ln in lines:
            m = _HEADING_RE.match(ln)
            if m:
                start_section(len(m.group(1)), m.group(2).strip())
            else:
                cur_body.append(ln)
        flush()
        if not sections:
            sections.append(ParsedSection(section_path=["全文"], level=1, text=text))
        return sections

    @staticmethod
    def _split_txt(text: str) -> List[ParsedSection]:
        """txt 逐行切分；识别 ATX(#) 与 setext(===/--- 下划线) 标题。

        层级约定：`=` 下划线 = 一级（通常是文档名），`-` 下划线 = 二级（章节），
        `#` 按 # 数量。标题栈只保留祖先，同级标题正确出栈。

        旧实现把所有标题无条件 append 进栈且从不弹出，导致 section_path 无限累积
        （如「包装清单对照表 / 扫地机 / 蓝牙耳机 / 净水器 / …」）。
        """
        lines = text.split("\n")
        sections: List[ParsedSection] = []
        stack: List[tuple] = []      # (level, title) 祖先链（不含当前节标题）
        cur: Optional[tuple] = None  # (level, title) 当前节标题
        cur_body: List[str] = []

        def flush():
            nonlocal cur, cur_body
            if cur is None and not cur_body:
                return
            body = "\n".join(cur_body).strip()
            sections.append(ParsedSection(
                section_path=[t for _, t in stack] + ([cur[1]] if cur else ["正文"]),
                level=(stack[-1][0] + 1 if stack else (cur[0] if cur else 1)),
                text=body,
            ))
            cur = None
            cur_body = []

        def start_section(lv: int, title: str):
            nonlocal cur
            prev = cur
            flush()
            if prev is not None and lv > prev[0]:
                stack.append(prev)
            while stack and stack[-1][0] >= lv:
                stack.pop()
            cur = (lv, title)

        for i, line in enumerate(lines):
            s = line.strip()
            if not s:
                continue
            # 跳过分隔线（标题下划线本身）
            if set(s) <= {"=", "-", " "} and len(s) >= 3:
                continue
            nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
            is_setext = bool(nxt) and set(nxt) <= {"=", "-", " "} and len(nxt) >= 3
            is_atx = s.startswith("#")
            if is_setext or is_atx:
                title = re.sub(r"^#+\s*", "", s).strip()
                if is_atx:
                    lv = len(s) - len(s.lstrip("#"))
                else:
                    lv = 1 if nxt.lstrip().startswith("=") else 2
                start_section(lv, title)
            else:
                cur_body.append(s)
        flush()
        if not sections:
            sections.append(ParsedSection(section_path=["全文"], level=1, text=text))
        return sections
