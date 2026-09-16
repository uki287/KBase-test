"""
splitter.py —— 结构化父子分块（对齐《开发技术文档》§6.2 / §3.2，V6.7 结构化升级）。

核心变化（解决"大文件被切碎、只回答零碎片段"）：
  旧：父块按 1536 硬切、子块按 512 滑窗 —— 会切断条款/条目，模型只看得到半句话。
  新：先识别【语义单元】（条款"第X条"、编号"1.2.3"、中文序号"一、"、括号编号、
      Markdown 标题），父块/子块都按单元边界聚合：
        - 单元 <= 目标长度：与其他单元合并；
        - 单元超目标但 <= 硬上限（如条款整条）：**整体成块，不切断**；
        - 仅当单元超过硬上限（超长章节无编号）才滑窗硬切。
  每个块记录四要素溯源 + 可选 clause_no（条号，供分层检索与引用展示）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


# 语义单元的起始特征（命中即视为新单元开始）
_CLAUSE_RE = re.compile(r"^\s*第[一二三四五六七八九十百千零〇0-9]+[条章节]")   # 第十二条 / 第3章
_MD_HEAD_RE = re.compile(r"^\s*#{1,6}\s")                                        # Markdown 标题
_CN_NUM_RE = re.compile(r"^\s*[一二三四五六七八九十]+[、.．]")                    # 一、 二.
_NUM_RE = re.compile(r"^\s*\d+(?:[.．]\d+)*[、.．\s]")                           # 1. / 1.2 / 3、
_PAREN_RE = re.compile(r"^\s*[（(]\s*\d+\s*[)）]")                               # （1） (2)
_TABLE_SEP_LINE = re.compile(r"^\s*\|?[\s:\-\|]+\|[\s:\-\|]*$")                 # markdown 分隔行 |---|


def _table_cells(line: str) -> List[str]:
    """拆表格行单元格（支持 | 分隔与制表符分隔），去掉首尾空列，保留中间空位以对齐列。"""
    s = line.strip().strip("|")
    parts = [c.strip() for c in (s.split("|") if "|" in line else s.split("\t"))]
    while parts and not parts[0]:
        parts.pop(0)
    while parts and not parts[-1]:
        parts.pop()
    return parts


def _is_table_row(line: str) -> bool:
    """表格行判定：至少 3 列（2 个分隔符），排除 |---| 分隔行。"""
    s = line.strip()
    if not s or _TABLE_SEP_LINE.match(s):
        return False
    return s.count("|") >= 2 or s.count("\t") >= 2


@dataclass
class Chunk:
    local_id: str                  # 文档内临时 id（落库后映射为 DB id）
    parent_local_id: Optional[str] # 父块 local_id；父块自身为 None
    content: str
    chunk_index: int               # 子块全局顺序（父块为 -1）
    section_path: List[str]
    char_start: int
    char_end: int
    is_parent: bool = False
    doc_name: str = ""
    clause_no: str = ""            # 条号/编号（如「第十二条」「1.2」），无则为空
    level: str = "clause"          # clause=条款级（默认）


class ParentChildSplitter:
    def __init__(self, chunk_size: int = 512, overlap: int = 64,
                 parent_chunk_size: int = 1536,
                 parent_hard_max: int = 4608, child_hard_max: int = 1024):
        assert 0 <= overlap < chunk_size, "overlap 必须 < chunk_size"
        assert parent_chunk_size >= chunk_size, "parent_chunk_size 应 >= chunk_size"
        self.chunk_size = chunk_size
        self.overlap = overlap
        self.parent_chunk_size = parent_chunk_size
        # 硬上限：单元超过它才滑窗硬切（保证条款整体成块，仅超长无编号章节才切）
        self.parent_hard_max = max(parent_hard_max, parent_chunk_size)
        self.child_hard_max = max(child_hard_max, chunk_size)

    # ---------------- 语义单元识别 ----------------
    @staticmethod
    def _is_unit_start(line: str) -> bool:
        s = line.strip()
        if not s:
            return False
        return bool(_CLAUSE_RE.match(s) or _MD_HEAD_RE.match(s) or _CN_NUM_RE.match(s)
                    or _NUM_RE.match(s) or _PAREN_RE.match(s))

    @staticmethod
    def _clause_no(text: str) -> str:
        """从单元首行提取条号/编号（用于引用展示与分层检索）。"""
        head = text.strip().split("\n", 1)[0]
        m = _CLAUSE_RE.match(head)
        if m:
            return m.group(0).strip()
        m = _NUM_RE.match(head) or _CN_NUM_RE.match(head)
        if m:
            return m.group(0).strip().rstrip("、.． ")
        return ""

    def _split_units(self, text: str) -> List[Tuple[str, int]]:
        """切语义单元，返回 [(单元文本, 在 text 内起始偏移)]。

        表格（pdf/docx/md 统一识别 | 或制表符分隔）按【整行】成单元，并用表头列名配对为
        「列名: 值 | 列名: 值」，避免"症状/原因"被切到不同块 —— 故障排查类问答的关键。
        """
        if not text or not text.strip():
            return []
        lines = text.split("\n")
        # 每行在 text 中的起始偏移
        offsets, pos = [], 0
        for ln in lines:
            offsets.append(pos)
            pos += len(ln) + 1

        units: List[Tuple[str, int]] = []
        cur_start: Optional[int] = None
        buf: List[str] = []
        i = 0
        while i < len(lines):
            ln = lines[i]
            if _is_table_row(ln):
                if buf:                                   # 表格前的正文先成单元
                    units.append(("\n".join(buf).strip(), cur_start))
                    buf, cur_start = [], None
                block: List[Tuple[str, int]] = []
                while i < len(lines) and (_is_table_row(lines[i]) or not lines[i].strip()):
                    if lines[i].strip():
                        block.append((lines[i], offsets[i]))
                    i += 1
                units.extend(self._table_units(block))
                continue
            if self._is_unit_start(ln) and buf:
                units.append(("\n".join(buf).strip(), cur_start))
                buf, cur_start = [ln], offsets[i]
            else:
                if not buf:
                    cur_start = offsets[i]
                buf.append(ln)
            i += 1
        if buf:
            units.append(("\n".join(buf).strip(), cur_start or 0))
        return [(self._clean(u), off) for u, off in units if u and self._clean(u)]

    @staticmethod
    def _table_units(block) -> List[Tuple[str, int]]:
        """表格行 → 单元：首行作表头，其余行拼「列名: 值」以保留完整语义。"""
        if not block:
            return []
        rows = [(_table_cells(ln), off) for ln, off in block]
        header, h_off = rows[0]
        out = [(" | ".join(header), h_off)]               # 表头也入单元，便于按列名检索
        for cells, off in rows[1:]:
            if len(cells) == len(header) and len(header) > 1:
                pairs = [f"{h}: {c}" for h, c in zip(header, cells) if c]
                out.append((" | ".join(pairs) if pairs else " | ".join(cells), off))
            else:
                out.append((" | ".join(cells), off))
        return out

    @staticmethod
    def _clean(text: str) -> str:
        """轻量清洗：去控制字符与 PDF 抽取产生的乱码残留。"""
        if not text:
            return ""
        t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
        t = re.sub(r"[�]{2,}", "", t)
        return t.strip()

    @staticmethod
    def is_noise(text: str, min_len: int = 15) -> bool:
        """噪声块判定：过短，或几乎不含中英文（表格碎片/乱码）。"""
        if not text or len(text.strip()) < min_len:
            return True
        letters = sum(1 for ch in text if ch.isalpha() or "\u4e00" <= ch <= "\u9fff")
        return letters < min_len * 0.3

    def section_blocks(self, sections):
        """章节级块（分层索引用）：每节按单元聚合为较大块，保持条款完整。

        返回 [(text, char_start, section_path)]，供 pipeline 落库为 level='section'。
        """
        out = []
        for sec in sections:
            text = (sec.text or "")
            if not text.strip():
                continue
            units = self._split_units(text) or [(self._clean(text), 0)]
            for g in self._pack(units, self.parent_hard_max, self.parent_hard_max * 2):
                t = "\n".join(u for u, _ in g).strip()
                if not t or self.is_noise(t):
                    continue
                out.append((t, sec.char_start + g[0][1], list(sec.section_path)))
        return out

    def _pack(self, units: List[Tuple[str, int]], max_size: int, hard_max: int):
        """按单元聚合为块：返回 [[(unit,offset), ...], ...]。

        - 累计不超 max_size 则合并；
        - 单单元超 max_size 但 <= hard_max：整体单独成块（不切断，保条款完整）；
        - 单单元 > hard_max：滑窗硬切成多个块。
        """
        groups, cur, cur_len = [], [], 0
        for u, off in units:
            ulen = len(u)
            if ulen > hard_max:                       # 超长：先落当前，再硬切
                if cur:
                    groups.append(cur); cur, cur_len = [], 0
                groups.extend(self._hard_split(u, off, max_size))
                continue
            if cur and cur_len + 1 + ulen > max_size:
                groups.append(cur); cur, cur_len = [], 0
            cur.append((u, off)); cur_len += ulen + (1 if cur_len else 0)
        if cur:
            groups.append(cur)
        return groups

    def _hard_split(self, text: str, base_off: int, size: int):
        """超长无编号文本：按句子/长度滑窗硬切（兜底）。"""
        step = max(size - self.overlap, 1)
        out, start = [], 0
        while start < len(text):
            seg = text[start:start + size]
            out.append([(seg, base_off + start)])
            if start + size >= len(text):
                break
            start += step
        return out

    # ---------------- 主入口 ----------------
    def split(self, doc_name: str, sections) -> List[Chunk]:
        """sections: List[ParsedSection]，每个含 text / section_path / char_start / char_end。"""
        chunks: List[Chunk] = []
        child_seq = 0
        p_idx = c_idx = 0
        for sec in sections:
            if not sec.text or not sec.text.strip():
                continue
            units = self._split_units(sec.text)
            if not units:
                units = [(sec.text.strip(), 0)]
            for g in self._pack(units, self.parent_chunk_size, self.parent_hard_max):
                ptext = "\n".join(u for u, _ in g).strip()
                if not ptext:
                    continue
                p_local = f"p{p_idx}"; p_idx += 1
                p_start = sec.char_start + g[0][1]
                chunks.append(Chunk(
                    local_id=p_local, parent_local_id=None, content=ptext,
                    chunk_index=-1, section_path=sec.section_path,
                    char_start=p_start, char_end=p_start + len(ptext),
                    is_parent=True, doc_name=doc_name,
                    clause_no=self._clause_no(ptext), level="parent",
                ))
                # 子块：在同一批单元内按 chunk_size 再聚合（仍不切断单元）
                for sg in self._pack(g, self.chunk_size, self.child_hard_max):
                    s_text = "\n".join(u for u, _ in sg).strip()
                    if not s_text:
                        continue
                    c_local = f"c{c_idx}"; c_idx += 1
                    s_start = sec.char_start + sg[0][1]
                    chunks.append(Chunk(
                        local_id=c_local, parent_local_id=p_local, content=s_text,
                        chunk_index=child_seq, section_path=sec.section_path,
                        char_start=s_start, char_end=s_start + len(s_text),
                        is_parent=False, doc_name=doc_name,
                        clause_no=self._clause_no(s_text), level="clause",
                    ))
                    child_seq += 1
        return chunks
