// AnswerBlock —— 一轮问答的展示单元：问题行 → 来源排 → 答案正文 → 操作行 → 接着问
import React, { useState } from 'react'
import SourceRow from './SourceRow.jsx'
import { api } from '../api.js'

const MASK = { position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.35)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000 }
const MODAL = { background: '#fff', borderRadius: 10, padding: '20px 24px', minWidth: 260, maxWidth: '90%', boxShadow: '0 8px 30px rgba(0,0,0,0.2)' }

export default function AnswerBlock({
  q, a, canOps, onCopy, onCopyWithSource, onRewrite, rwBusy, onFeedback, suggests, onSend,
  pending = false, onRetry,
}) {
  const refused = !!a?.is_refused
  const streaming = !!a?.streaming
  const showHuman = a?.suggest_human ?? refused
  const [humanOpen, setHumanOpen] = useState(false)
  const [hotline, setHotline] = useState('')
  const [humanLoading, setHumanLoading] = useState(false)
  const openHuman = async () => {
    setHumanOpen(true)
    if (hotline) return
    setHumanLoading(true)
    try {
      const r = await api.get('/chat/hotline')
      setHotline((r && r.hotline) || '')
    } catch {
      setHotline('')
    } finally {
      setHumanLoading(false)
    }
  }

  return (
    <section className="qa-block">
      <div className="q-line">{q?.content}</div>

      {/* 来源排：仅当有引用且未拒答 */}
      {a && !refused && a.citations?.length > 0 && (
        <SourceRow citations={a.citations} onCopy={onCopy} />
      )}

      {/* 答案正文 / 拒答卡 / 未完成终态 */}
      {refused ? (
        <div className="refuse-card">
          <b>知识库中未找到可靠依据</b>
          <div className="hint">该问题超出当前知识库覆盖范围，建议补充相关资料，或换一种问法再试。</div>
          {showHuman && (
            <div className="refuse-ops">
              <button type="button" className="btn sm" onClick={openHuman}>转人工客服</button>
            </div>
          )}
        </div>
      ) : (!a && !pending) ? (
        /* 终态：该轮只有提问没有回答（答案未落库/生成中断）——
           不再无限显示「检索知识库…」，给出明确出口（V6.16） */
        <div className="orphan-card">
          <b>该问题未完成生成</b>
          <div className="hint">可能是生成过程中断，或回答尚未写入。可重新生成，或换一种问法。</div>
          <div className="orphan-ops">
            <button type="button" className="btn sm" onClick={onRetry}>重新生成</button>
          </div>
        </div>
      ) : (
        <div className="ans-body">
          {a
            ? (streaming && !a.content
                ? <span className="gen-hint">检索知识库…</span>
                : <>{a.content}{streaming && a.content && <span className="caret">▍</span>}</>)
            : <span className="gen-hint">检索知识库…</span>}
        </div>
      )}

      {/* 客服话术（生成后内嵌展示） */}
      {a?.csText && (
        <div className="csbox">
          <div className="hint" style={{ marginBottom: 4 }}>客服话术（可直接发给客户）</div>
          <div>{a.csText}</div>
          <div className="opbar"><a onClick={() => onCopy(a.csText, '话术已复制')}>复制话术</a></div>
        </div>
      )}

      {/* 元信息 + 操作行 + 接着问：流式结束后才出 */}
      {a && !streaming && (
        <>
          <div className="ans-meta">
            {a.latency != null && <span>{a.latency}ms</span>}
            {a.used_rounds > 0 && <span>已结合上文 {a.used_rounds} 轮</span>}
            {a.mode === 'fallback' && <span style={{ color: 'var(--warn)' }}>引用回显 · 未配置大模型</span>}
            {a.mode !== 'fallback' && <span className="ai-label">AI 生成 · 仅供参考</span>}
            {!refused && a.message_id && (
              <span>
                {a.fb === 1 ? '👍' : <a onClick={() => onFeedback(1)} style={{ cursor: 'pointer' }}>👍</a>}{' '}
                {a.fb === -1 ? '👎' : <a onClick={() => onFeedback(-1)} style={{ cursor: 'pointer' }}>👎</a>}
              </span>
            )}
          </div>

          {!refused && a.content && (
            <div className="ans-ops">
              <a onClick={() => onCopy(a.content, '答案已复制')}>复制答案</a>
              {a.citations?.length > 0 && <a onClick={() => onCopyWithSource(a)}>复制含来源</a>}
              {canOps && <a onClick={onRewrite}>{rwBusy ? '生成中…' : '转为客服话术'}</a>}
            </div>
          )}

          {!refused && suggests?.length > 0 && (
            <div className="next-list">
              <div className="next-name">接着问</div>
              {suggests.map((s, k) => (
                <button key={k} type="button" className="next-item" onClick={() => onSend(s)}>{s}</button>
              ))}
            </div>
          )}
        </>
      )}
      {humanOpen && (
        <div style={MASK} onClick={() => setHumanOpen(false)}>
          <div style={MODAL} onClick={(e) => e.stopPropagation()}>
            <div style={{ fontWeight: 600, marginBottom: 10 }}>转人工客服</div>
            {humanLoading ? (
              <div className="hint">加载中…</div>
            ) : hotline ? (
              <>
                <div className="hint" style={{ marginBottom: 4 }}>客服热线</div>
                <div style={{ fontSize: 18, fontWeight: 700, letterSpacing: 1, margin: '4px 0 14px' }}>{hotline}</div>
                <div style={{ display: 'flex', gap: 8 }}>
                  <button type="button" className="btn primary sm" onClick={() => onCopy(hotline, '热线已复制')}>复制号码</button>
                  <button type="button" className="btn sm" onClick={() => setHumanOpen(false)}>关闭</button>
                </div>
              </>
            ) : (
              <div className="hint">暂未配置客服热线，请联系管理员。</div>
            )}
          </div>
        </div>
      )}
    </section>
  )
}
