// SourceRow —— 答案的「依据」以编号卡片成排呈现；点击在【本区】展开完整原文（替代原抽屉）
import React, { useState } from 'react'
import { api } from '../api.js'

const lastSeg = (p) => String(p || '').split('/').map((s) => s.trim()).filter(Boolean).pop() || ''

export default function SourceRow({ citations, onCopy }) {
  const [openId, setOpenId] = useState(null)
  const [detail, setDetail] = useState(null)
  const [loading, setLoading] = useState(false)

  if (!citations || !citations.length) return null

  const toggle = async (chunkId) => {
    if (openId === chunkId) { setOpenId(null); setDetail(null); return }
    setOpenId(chunkId); setLoading(true); setDetail(null)
    try {
      setDetail(await api.get(`/chat/citations/${chunkId}`))
    } catch (e) {
      setDetail({ content: `加载失败：${e.message}` })
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="src-wrap">
      <div className="src-label">依据 {citations.length} 条 · 点击查看原文</div>
      <div className="src-row">
        {citations.map((c, i) => (
          <button key={`${c.chunk_id}-${i}`} type="button"
            className={'src-card' + (openId === c.chunk_id ? ' on' : '')}
            onClick={() => toggle(c.chunk_id)}
            title={`《${c.doc_name}》${c.section_path ? ' · ' + c.section_path : ''}`}>
            <span className="src-badge">{i + 1}</span>
            <span className="src-txt">
              <span className="src-sec">{lastSeg(c.section_path) || c.doc_name}</span>
              <span className="src-doc">{c.doc_name}</span>
            </span>
          </button>
        ))}
      </div>

      {openId != null && (
        <div className="src-panel">
          {loading && <div className="hint">加载原文中…</div>}
          {detail && (
            <>
              <div className="hint" style={{ marginBottom: 8 }}>
                《{detail.doc_name}》{detail.section_path ? ` · ${detail.section_path}` : ''}
                {detail.level ? ` · ${detail.level === 'section' ? '章节级' : '条款级'}` : ''}
                {detail.clause_no ? ` · ${detail.clause_no}` : ''}
                {detail.char_start != null ? ` · 原文位置 ${detail.char_start}~${detail.char_end}` : ''}
              </div>
              <div className="src-content">{detail.content}</div>
              {detail.content && (
                <div className="opbar">
                  <a onClick={() => onCopy(detail.content, '原文已复制')}>复制原文</a>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  )
}
