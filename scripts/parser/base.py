"""
base.py —— 解析器抽象基类、文档/章节数据结构、通用清洗规则。

对齐《开发技术文档》§6.2 与 PRD §3.2 溯源四要素：
    doc_name / section_path / chunk_index / char_start~char_end
"""
from __future__ import annotations

import re
import hashlib
from dataclasses import dataclass, field
from typing import List, Optional


# ---------- 数据结构 ----------

@dataclass
class ParsedSection:
    """一个逻辑章节（按标题层级切分得到）。"""
    section_path: List[str]          # 章节路径，如 ["售后政策", "退换货", "七天无理由"]
    level: int = 1                   # 标题层级（1 最高）
    text: str = ""                   # 章节正文（已清洗）
    char_start: int = 0              # 相对整篇原始文档的起始字符偏移（溯源用）
    char_end: int = 0                # 相对整篇原始文档的结束字符偏移（含）


@dataclass
class ParsedDoc:
    """一份文档解析后的结果。"""
    file_path: str
    file_type: str                   # pdf / docx / md / txt
    file_name: str                   # 含扩展名的文件名
    raw_text: str = ""               # 全篇原始文本（清洗前，用于 char 偏移计算）
    sections: List[ParsedSection] = field(default_factory=list)
    file_hash: str = ""              # SHA256，去重与增量更新用
    is_scanned: bool = False         # 疑似扫描件（无文本层）
    warnings: List[str] = field(default_factory=list)


# ---------- 抽象基类 ----------

class Parser:
    """四格式解析器统一接口。子类实现 parse()。"""

    def parse(self, path: str) -> ParsedDoc:
        raise NotImplementedError

    # 工具方法：计算文件哈希（任务 3 步骤 6 去重）
    @staticmethod
    def sha256_of(path: str, chunk_size: int = 1 << 20) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for blk in iter(lambda: f.read(chunk_size), b""):
                h.update(blk)
        return h.hexdigest()


# ---------- 通用清洗规则（任务 3 步骤 1/2：去页眉页脚/水印/合并断行）----------

_PAGE_FOOTER_RE = re.compile(r"^\s*-\s*\d+\s*-?\s*$")          # 形如  "- 3 -" 的页码
_SECTION_MARK_RE = re.compile(r"^\s*第\s*[一二三四五六七八九十\d]+\s*页\s*$")
_WATERMARK_TOKENS = (" confidential", " 机密", " draft", " 草稿", " copyright")
_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff\ufffe"), None)


def clean_text(s: str) -> str:
    """通用文本清洗：
    - 去零宽字符 / BOM
    - 合并被换行切断的中文行（连续中文不保留换行）
    - 压缩多余空白行
    """
    if not s:
        return ""
    s = s.translate(_ZERO_WIDTH)
    # 去掉 CR，统一 LF
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    lines = s.split("\n")
    out: List[str] = []
    buf = ""
    _is_sep = lambda x: len(x) >= 3 and all(ch in "=- " for ch in x)   # === / --- 分隔线
    for ln in lines:
        t = ln.strip()
        if t == "":
            if buf:
                out.append(buf)
                buf = ""
            continue
        # 中文行被硬换行切断：上一行不以句末标点结尾、且本行以中文开头 -> 合并
        # 但若任一侧是标题分隔线，不合并，避免破坏章节结构
        if buf and buf[-1] not in "。！？；：,.!?;:\n" and re.match(r"^[\u4e00-\u9fff]", t):
            if _is_sep(buf) or _is_sep(t):
                out.append(buf)
                buf = t
            else:
                buf = buf + t
        else:
            if buf:
                out.append(buf)
            buf = t
    if buf:
        out.append(buf)
    text = "\n".join(out)
    # 压缩 3 个以上空行为 1 个
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def is_header_footer(line: str) -> bool:
    """判断单行是否像页眉/页脚（任务 3 验收：去页眉页脚）。"""
    t = line.strip()
    if not t:
        return False
    if _PAGE_FOOTER_RE.match(t) or _SECTION_MARK_RE.match(t):
        return True
    # 极短且含水印关键词
    low = t.lower()
    if len(t) <= 30 and any(tok in low for tok in _WATERMARK_TOKENS):
        return True
    return False


def looks_like_scanned(doc: ParsedDoc) -> bool:
    """扫描件检测（任务书 6.3 声明扫描件不适用，提前筛除）。

    规则：抽取文本后 CJK 占比过低或总字符过少 -> 判定无有效文本层。
    """
    cjk = len(re.findall(r"[\u4e00-\u9fff]", doc.raw_text or ""))
    total = len(doc.raw_text or "")
    # 阈值：正文太少或中文占比过低，视为扫描件/无文本层
    return total < 50 or (cjk / max(total, 1)) < 0.05


def locate_span(raw: str, text: str, pad: int = 20):
    """把清洗后的块内容锚定回原始文档，返回 [start, end] 字符偏移（溯源闭环用）。

    清洗会合并被换行切断的行（去 \\n），使块内容不再是原文逐字子串。
    故在「去所有空白」归一化文本上定位首尾各 pad 个字符，再映射回原始偏移，
    这样合并行/差异空白都不影响溯源闭环。
    """
    if not text:
        return (0, min(len(raw), 1))

    def norm(s: str) -> str:
        return re.sub(r"\s+", "", s)

    raw_n = norm(raw)
    tn = norm(text)
    head = tn[:pad]
    tail = tn[-pad:] if len(tn) > pad else head
    if not head:
        return (0, min(len(raw), 1))

    si = raw_n.find(head)
    if si < 0:
        si = 0
    ti = raw_n.find(tail, si) if tail != head else si
    if ti < 0:
        ti = si + len(head)

    def to_orig(idx_n: int) -> int:
        cnt = 0
        for oi, ch in enumerate(raw):
            if not ch.isspace():
                if cnt >= idx_n:
                    return oi
                cnt += 1
        return len(raw)

    return (to_orig(si), to_orig(min(ti + len(tail), len(raw_n))))
