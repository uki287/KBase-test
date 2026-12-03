# -*- coding: utf-8 -*-
"""P0-3 回归：增量脱敏与整段一致、跨切片不漏、命中不重复。"""
from __future__ import annotations

import asyncio
import unittest

from backend.core import sensitive
from backend.db import init_db

ENT = "ENT_DEFAULT"
WORD_A = "演示违禁词甲"
WORD_B = "演示违禁词乙"


def _stream(text, chunk):
    pieces = [text[i:i + chunk] for i in range(0, len(text), chunk)]
    return "".join(piece for piece, _ in sensitive.mask_stream(pieces, ENT))


class StreamMaskTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()

    def test_max_word_len(self):
        self.assertGreaterEqual(sensitive.max_word_len(ENT), len(WORD_A))

    def test_stream_equals_full_mask(self):
        text = f"前缀{WORD_A}中间{WORD_B}后缀"
        full, _ = sensitive.mask(text, ENT)
        for chunk in (1, 2, 3, 5, 7, 11, 90):
            with self.subTest(chunk=chunk):
                self.assertEqual(_stream(text, chunk), full)

    def test_no_plaintext_across_boundary(self):
        # 把敏感词拆到相邻两个 delta 中，逐一切分点验证不漏明文
        text = "开头" + WORD_A + "结尾"
        for split in range(2, len(text)):
            with self.subTest(split=split):
                pieces = [text[:split], text[split:]]
                out = "".join(piece for piece, _ in sensitive.mask_stream(pieces, ENT))
                self.assertNotIn(WORD_A, out)
                self.assertEqual(out, sensitive.mask(text, ENT)[0])

    def test_hits_reported_once_per_occurrence(self):
        text = f"{WORD_A}中间{WORD_A}{WORD_B}"
        pieces = [text[i:i + 4] for i in range(0, len(text), 4)]
        words = []
        for _, hit in sensitive.mask_stream(pieces, ENT):
            words.extend(hit)
        self.assertEqual(sorted(words), sorted([WORD_A, WORD_A, WORD_B]))

    def test_empty_input(self):
        self.assertEqual(list(sensitive.mask_stream([], ENT)), [])


class AsyncStreamMaskTest(unittest.IsolatedAsyncioTestCase):
    async def test_async_wrapper_matches_full_mask(self):
        text = f"开头{WORD_A}中间{WORD_B}结尾"

        async def gen():
            for i in range(0, len(text), 3):
                yield text[i:i + 3]

        out = ""
        async for piece, _ in sensitive.mask_stream_async(gen(), ENT):
            out += piece
        self.assertEqual(out, sensitive.mask(text, ENT)[0])

    async def test_emits_before_generation_finishes(self):
        """首个安全前缀必须在生成结束前产出（真流式的核心行为）。"""
        gate = asyncio.Event()

        async def gen():
            yield "前缀" * 10          # 第一段足够长，可立即推送
            await gate.wait()           # 模拟模型仍在生成后续内容
            yield "尾部"

        agen = sensitive.mask_stream_async(gen(), ENT)
        first, _ = await agen.__anext__()
        self.assertTrue(first)
        gate.set()
        rest = [piece async for piece, _ in agen]
        self.assertEqual(first + "".join(rest), "前缀" * 10 + "尾部")


if __name__ == "__main__":
    unittest.main()
