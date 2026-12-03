"""
pipeline.py —— 任务 3 编排：解析 → 清洗 → 分块 → 去重 → 落库 →（向量化）。

- ingest_file: 单文件入库，含重复拦截与增量更新；传入 doc_id 时跳过建文档/去重（kb 上传后台任务用）
- vectorize: BGE 编码未向量化子块，**追加**写入既有 FAISS 索引（不覆盖旧向量）
- rebuild_index: 删除文档/块后，重编码剩余子块并全量重写索引与映射（跨企业；
  只负责"已有块重编码"，从原始文件重建请用 scripts/rebuild_kb.py）
"""
from __future__ import annotations

import os
import time
from typing import Dict, List, Union

from . import get_parser
from .splitter import ParentChildSplitter
from .store import SQLiteStore
from .base import locate_span

SUPPORTED = ("pdf", "docx", "md", "txt")


def _write_index_atomic(index, index_path: str) -> None:
    """先写同目录临时文件再 os.replace 覆盖，读者永远看到完整索引。

    直接 write_index 到正式路径时，重建期间（含失败）读者可能读到半截文件而 500。
    """
    import faiss
    os.makedirs(os.path.dirname(index_path) or ".", exist_ok=True)
    tmp = f"{index_path}.tmp.{os.getpid()}"
    try:
        faiss.write_index(index, tmp)
        os.replace(tmp, index_path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _load_model(model: Union[str, object]):
    """model 可为权重路径(str)或已加载实例（避免重复加载）。"""
    if isinstance(model, str):
        from sentence_transformers import SentenceTransformer
        return SentenceTransformer(model)
    return model


def ingest_file(store: SQLiteStore, path: str,
                splitter: ParentChildSplitter,
                doc_id: Union[int, None] = None,
                doc_name: Union[str, None] = None) -> Dict:
    """单文件入库。doc_id=None：完整流程（查重→建文档）；doc_id 给定：跳过查重/建文档。

    doc_name：覆盖 chunk.doc_name（kb 上传场景落盘文件已改名，须用原始文件名，避免溯源带时间戳前缀）。
    """
    ext = path.rsplit(".", 1)[-1].lower()
    if ext not in SUPPORTED:
        return {"path": path, "skipped": "unsupported_type"}
    try:
        parser = get_parser(ext)
        doc = parser.parse(path)
    except Exception as e:
        return {"path": path, "error": f"parse_failed: {e}"}

    if doc.is_scanned:
        return {"path": path, "skipped": "scanned", "warnings": doc.warnings}

    if doc_id is None:
        existing = store.find_by_hash(doc.file_hash)
        if existing is not None:
            return {"path": path, "duplicate": True, "doc_id": existing,
                    "note": "相同文件哈希，已拦截重复入库"}

    doc_name = doc_name or os.path.splitext(doc.file_name)[0]
    chunks = splitter.split(doc_name, doc.sections)
    if not chunks:
        return {"path": path, "skipped": "no_content"}

    if doc_id is None:
        doc_id = store.insert_document(
            doc.file_name, doc.file_type, os.path.getsize(path), doc.file_hash, path)

    local2db: Dict[str, int] = {}
    n_parent = n_child = 0
    for ch in chunks:
        # 噪声子块（表格碎片/乱码）不入库，避免污染召回
        if not ch.is_parent and splitter.is_noise(ch.content):
            continue
        # 溯源闭环：用块内容锚定回原始文档，得到真实 char 偏移
        cs, ce = locate_span(doc.raw_text, ch.content)
        pid = local2db.get(ch.parent_local_id) if ch.parent_local_id else None
        cid = store.insert_chunk(
            doc_id, pid, ch.content, ch.chunk_index,
            " / ".join(ch.section_path), cs, ce, ch.is_parent,
            level=ch.level, clause_no=ch.clause_no)
        local2db[ch.local_id] = cid
        n_parent += int(ch.is_parent)
        n_child += int(not ch.is_parent)
    # 分层索引：章节级块（供"概述/有哪些/总结"类问题召回，内容更完整）
    n_section = 0
    for text, s_start, sec_path in splitter.section_blocks(doc.sections):
        store.insert_chunk(doc_id, None, text, -1, " / ".join(sec_path),
                           s_start, s_start + len(text), False,
                           level="section", clause_no="")
        n_section += 1
    store.set_doc_name(doc_id, doc_name)
    store.set_chunk_count(doc_id, n_parent + n_child + n_section)
    return {"path": path, "doc_id": doc_id, "sections": len(doc.sections),
            "parents": n_parent, "children": n_child, "section_blocks": n_section,
            "file_type": doc.file_type, "warnings": doc.warnings}


def vectorize(store: SQLiteStore, model: Union[str, object], index_path: str) -> Dict:
    """BGE 编码未向量化子块并【追加】写入 FAISS（vid_base = 现有索引大小，不覆盖旧向量）。

    model 传权重路径或已加载的编码器实例；无待处理块返回 skipped。
    """
    rows = store.unvectorized_chunks()
    if not rows:
        return {"skipped": "no_unvectorized", "index_path": index_path}
    t0 = time.time()
    try:
        import numpy as np
        import faiss
        mdl = _load_model(model)
        texts = [r[1] for r in rows]
        # 建库侧编码正文，不加查询前缀（BGE：查询前缀仅用于检索侧）
        embs = np.asarray(mdl.encode(texts, normalize_embeddings=True,
                                     show_progress_bar=False), dtype="float32")
        dim = embs.shape[1]
        index = faiss.read_index(index_path) if os.path.exists(index_path) else faiss.IndexFlatIP(dim)
        base = index.ntotal
        index.add(embs)
        _write_index_atomic(index, index_path)
    except Exception as e:
        return {"error": f"vectorize_failed: {e}"}

    for (cid, _), vid in zip(rows, range(base, base + len(rows))):
        store.set_vectorized(cid, vid)
    return {"encoded": len(rows), "dim": dim, "vector_base": base,
            "index_path": index_path, "elapsed_sec": round(time.time() - t0, 1)}


def rebuild_index(store: SQLiteStore, model: Union[str, object], index_path: str) -> Dict:
    """删除文档/块后重编码剩余子块，全量重写【共享】索引与映射。

    与旧实现的差别（P1-3）：
      - 块读取与映射重写都跨企业。faiss.index 全库只有一份，按单企业重建
        （旧 `ready_child_rows` + `reset_vector_meta`）会把别企业向量清空。
      - 索引先写临时文件再 os.replace，重建期间在线请求继续用旧索引，不会 500。
      - 剩余为 0 时写 0 向量的同维索引，而不是删文件（检索侧读不到文件会抛异常）。
    本函数只做"已有块重编码"；从原始文件全量重建请用 scripts/rebuild_kb.py。
    """
    import numpy as np
    import faiss
    t0 = time.time()
    mdl = _load_model(model)
    rows = store.all_ready_child_rows()
    if not rows:
        dim = None
        if os.path.exists(index_path):
            try:
                dim = faiss.read_index(index_path).d
            except Exception:
                dim = None
        if dim:
            _write_index_atomic(faiss.IndexFlatIP(dim), index_path)
        store.rewrite_vector_meta([])
        return {"encoded": 0, "index_emptied": True,
                "elapsed_sec": round(time.time() - t0, 1)}

    embs = np.asarray(mdl.encode([r[1] for r in rows], normalize_embeddings=True,
                                 show_progress_bar=False), dtype="float32")
    dim = embs.shape[1]
    index = faiss.IndexFlatIP(dim)
    index.add(embs)
    _write_index_atomic(index, index_path)
    # 索引与映射是两处存储，只能顺序换：先索引后映射，窗口内新建的检索器
    # 可能用到旧映射，下一次 invalidate 即恢复（删/改块调用方随后都会 invalidate）
    store.rewrite_vector_meta([(cid, i, ent, did)
                               for i, (cid, _text, ent, did) in enumerate(rows)])
    return {"encoded": len(rows), "dim": dim, "index_path": index_path,
            "elapsed_sec": round(time.time() - t0, 1)}
