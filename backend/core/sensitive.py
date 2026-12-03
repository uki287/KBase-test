# -*- coding: utf-8 -*-
"""sensitive.py —— 敏感词双向过滤（Trie 前缀树）。

职责：
  1. 组装词表 = 只读【基线词库文件】 + 该企业的【自定义词表】（DB sensitive_word）
  2. 提供两个纯函数给链路调用：输入侧 check()（拦截）、输出侧 mask()（脱敏替换）

设计要点（对齐 FeatureSpec_敏感词双向过滤_V1.0）：
  - **短词守卫**：长度 ≤ 2 的词默认不生效，需管理员显式勾选 allow_short —— 短词是误杀主因。
  - **只做大小写与全半角归一化**，不做繁简/拼音/谐音/拆字变体识别（变体识别会指数级放大误杀）。
  - **进程内缓存**：词表编译成 Trie 后缓存，读路径零 IO；写操作后 invalidate() 重建，秒级生效。
  - **降级**：基线文件缺失/损坏时只记告警、以"仅自定义词表"继续运行，**不阻断服务启动**。

注意：基线词库内容需按 Q3 结论从**许可证明确**的开源库导入，见
`backend/core/data/README_基线词库.md`。本文件不含任何正式词库内容。
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..db import get_conn

# 词表缓存：enterprise_id -> Trie（词表变更后 invalidate）
_cache: Dict[str, dict] = {}
_lock = threading.RLock()

_BASELINE_PATH = Path(__file__).resolve().parent / "data" / "sensitive_base.txt"

SHORT_WORD_LEN = 2          # 长度 ≤ 该值的词受短词守卫约束
_END = "\x00"               # Trie 终结标记


# --------------------------------------------------------------------------
# 归一化：大小写 + 全角 ASCII → 半角（1 字符 → 1 字符，故下标可与原文一一对应）
# --------------------------------------------------------------------------
def _normalize(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:            # 全角 ! ~ → 半角
            out.append(chr(code - 0xFEE0))
        elif code == 0x3000:                     # 全角空格
            out.append(" ")
        else:
            out.append(ch.lower())
    return "".join(out)


# --------------------------------------------------------------------------
# 词表加载
# --------------------------------------------------------------------------
def load_baseline() -> List[str]:
    """读取基线词库文件。缺失/损坏 → 返回 [] 并打告警（降级，不抛异常）。"""
    try:
        raw = _BASELINE_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        print(f"[sensitive] 基线词库缺失，已降级为仅自定义词表：{_BASELINE_PATH}", flush=True)
        return []
    except Exception as e:
        print(f"[sensitive] 基线词库读取失败，已降级：{e}", flush=True)
        return []
    words = []
    for line in raw.splitlines():
        w = line.strip()
        if not w or w.startswith("#"):
            continue
        words.append(_normalize(w))
    return words


def load_custom(enterprise_id: str) -> List[Tuple[str, bool]]:
    """读取该企业启用的自定义词，返回 [(归一化词, allow_short)]。"""
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT word, allow_short FROM sensitive_word WHERE enterprise_id=? AND enabled=1",
            (enterprise_id,)).fetchall()
    except Exception as e:
        print(f"[sensitive] 自定义词表读取失败，已降级：{e}", flush=True)
        return []
    finally:
        conn.close()
    return [(_normalize(r["word"]), bool(r["allow_short"])) for r in rows if (r["word"] or "").strip()]


def _build(enterprise_id: str) -> dict:
    """编译 Trie：{节点…, _END: True}。短词守卫在此处统一生效。"""
    root: dict = {}
    words = [(w, False) for w in load_baseline()] + load_custom(enterprise_id)
    kept = skipped = 0
    max_len = 0
    for w, allow_short in words:
        if not w:
            continue
        if len(w) <= SHORT_WORD_LEN and not allow_short:
            skipped += 1
            continue
        node = root
        for ch in w:
            node = node.setdefault(ch, {})
        node[_END] = True
        kept += 1
        max_len = max(max_len, len(w))
    return {"root": root, "count": kept, "skipped_short": skipped, "max_len": max_len,
            "baseline_ok": _BASELINE_PATH.exists()}


def _get(enterprise_id: str) -> dict:
    with _lock:
        t = _cache.get(enterprise_id)
        if t is None:
            t = _build(enterprise_id)
            _cache[enterprise_id] = t
        return t


def invalidate(enterprise_id: Optional[str] = None) -> None:
    """词表变更后调用：重建缓存（传 None 清空全部）。"""
    with _lock:
        if enterprise_id is None:
            _cache.clear()
        else:
            _cache.pop(enterprise_id, None)


def stats(enterprise_id: str) -> dict:
    """词表概况，供后台展示。"""
    t = _get(enterprise_id)
    return {"word_count": t["count"], "skipped_short": t["skipped_short"],
            "max_word_len": t["max_len"], "baseline_ok": t["baseline_ok"],
            "short_word_len": SHORT_WORD_LEN}


# --------------------------------------------------------------------------
# 匹配
# --------------------------------------------------------------------------
def scan(text: str, enterprise_id: str) -> List[Tuple[int, int, str]]:
    """扫描文本，返回 [(起, 止, 命中词)]；止为开区间下标（可直接切片）。"""
    if not text:
        return []
    root = _get(enterprise_id)["root"]
    if not root:
        return []
    norm = _normalize(text)
    n = len(norm)
    hits: List[Tuple[int, int, str]] = []
    i = 0
    while i < n:
        node = root
        j = i
        last = -1
        while j < n:
            nxt = node.get(norm[j])
            if nxt is None:
                break
            node = nxt
            j += 1
            if _END in node:
                last = j
        if last > i:                      # 取该位置起的最长匹配
            hits.append((i, last, text[i:last]))
            i = last                      # 命中后跳过，避免重叠重复计数
        else:
            i += 1
    return hits


def check(text: str, enterprise_id: str) -> Optional[str]:
    """输入侧：命中返回命中的词（供落库），未命中返回 None。"""
    hits = scan(text, enterprise_id)
    return hits[0][2] if hits else None


def _mask_with_spans(text: str, enterprise_id: str):
    """输出侧内部实现：返回 (脱敏文本, [(起, 止, 命中词)])，供整段与增量共用。"""
    hits = scan(text, enterprise_id)
    if not hits:
        return text, []
    chars = list(text)
    for start, end, _ in hits:
        for k in range(start, end):
            chars[k] = "*"
    return "".join(chars), hits


def mask(text: str, enterprise_id: str) -> Tuple[str, List[str]]:
    """输出侧：命中词逐字替换为 *，返回 (处理后文本, 命中词列表)。"""
    out, hits = _mask_with_spans(text, enterprise_id)
    return out, [w for _, _, w in hits]


def max_word_len(enterprise_id: str) -> int:
    """当前企业生效词库的最长词长（增量脱敏保留尾部的依据）。"""
    return int(_get(enterprise_id)["max_len"])


class _StreamMasker:
    """增量脱敏状态机：同步/异步生成器共用，保证跨切片敏感词不漏。"""

    def __init__(self, enterprise_id: str):
        self.enterprise_id = enterprise_id
        # 尾部保留「最长词长-1」个字符，使被切片拆开的词下一轮能完整匹配
        self.keep = max(1, max_word_len(enterprise_id) - 1)
        self.tail = ""
        self.base = 0            # tail[0] 在完整文本中的绝对下标
        self.reported = set()    # 已上报命中的绝对起点，避免跨轮重复落库

    def feed(self, delta: str):
        """喂入一个增量，返回 (可安全推送的前缀, 本轮新确认的命中词)。"""
        buf = self.tail + delta
        out, spans = _mask_with_spans(buf, self.enterprise_id)
        emit_len = max(0, len(out) - self.keep)
        emit, self.tail = out[:emit_len], out[emit_len:]
        words = []
        for start, end, word in spans:
            abs_start = self.base + start
            # 命中起点已进入推送前缀即可上报（词已被完整识别并脱敏）；整词都在尾部则留到下一轮
            if start < emit_len and abs_start not in self.reported:
                self.reported.add(abs_start)
                words.append(word)
        self.base += emit_len
        return emit, words

    def flush(self):
        """流结束：推送剩余尾部并上报其中尚未上报的命中。"""
        if not self.tail:
            return "", []
        out, spans = _mask_with_spans(self.tail, self.enterprise_id)
        words = []
        for start, _, word in spans:
            abs_start = self.base + start
            if abs_start not in self.reported:
                self.reported.add(abs_start)
                words.append(word)
        self.tail = ""
        return out, words


def mask_stream(text_iter, enterprise_id: str):
    """同步增量脱敏：yield (安全文本, 本轮新命中词列表)。"""
    m = _StreamMasker(enterprise_id)
    for delta in text_iter:
        emit, words = m.feed(delta)
        if emit:
            yield emit, words
    emit, words = m.flush()
    if emit:
        yield emit, words


async def mask_stream_async(text_iter, enterprise_id: str):
    """异步增量脱敏：供 async for 的 LLM 流使用。"""
    m = _StreamMasker(enterprise_id)
    async for delta in text_iter:
        emit, words = m.feed(delta)
        if emit:
            yield emit, words
    emit, words = m.flush()
    if emit:
        yield emit, words
