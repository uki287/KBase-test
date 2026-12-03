// AnswerBlock —— 一轮问答的展示单元：问题行 → 来源排 → 答案正文 → 操作行 → 接着问
import React, { useEffect, useState } from 'react'
import SourceRow from './SourceRow.jsx'
import { api, auth, onAuthClear } from '../api.js'

const MASK = { position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.35)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000 }
const MODAL = { background: '#fff', borderRadius: 10, padding: '20px 24px', minWidth: 260, maxWidth: '90%', boxShadow: '0 8px 30px rgba(0,0,0,0.2)' }

/* 拒答卡文案兜底（后台未配置时使用；后台「配置中心 → 客服与转人工」可改） */
const DEFAULT_REJECT_TITLE = '知识库中未找到可靠依据'
const DEFAULT_REJECT_HINT = '该问题超出当前知识库覆盖范围，建议补充相关资料，或换一种问法再试。'

/* 转人工配置：一页可能挂多个 AnswerBlock，用模块级缓存保证只请求一次。
   缓存按【登录账号 + 企业】分键，并提供失效入口 —— 否则同一浏览器换账号后
   会继续沿用上一账号/企业的拒答文案与客服热线（跨租户信息泄漏）。 */
let _supportCache = null          // { key, data }
let _supportPromise = null        // { key, promise }
function supportKey() {
  const u = auth.user
  return `${u?.enterprise_id || ''}|${u?.username || ''}`
}
export function invalidateSupportCache() {
  _supportCache = null
  _supportPromise = null
}
// 登出/换账号时自动失效（auth.clear 触发），避免跨账号沿用上一企业的配置
onAuthClear(invalidateSupportCache)
function loadSupport() {
  const key = supportKey()
  if (_supportCache && _supportCache.key === key) return Promise.resolve(_supportCache.data)
  if (!_supportPromise || _supportPromise.key !== key) {
    const p = api.get('/config/support')
      .then((r) => { _supportCache = { key, data: r || {} }; return _supportCache.data })
      .catch(() => { _supportPromise = null; return null })
    _supportPromise = { key, promise: p }
  }
  return _supportPromise.promise
}

export default function AnswerBlock({
  q, a, canOps, onCopy, onCopyWithSource, onRewrite, rwBusy, onFeedback, suggests, onSend,
  pending = false, onRetry,
}) {
  const refused = !!a?.is_refused
  const streaming = !!a?.streaming
  // 转人工配置（后台可配）：拒答文案 / 热线 / 入口开关
  const [support, setSupport] = useState(null)
  useEffect(() => {
    if (!refused) return
    let alive = true
    loadSupport().then((s) => { if (alive) setSupport(s) })
    return () => { alive = false }
  }, [refused])
  // 转人工入口是否展示，以【后台配置】为准：
  //  - 实时答完的 done 事件带 suggest_human（后端按当时的配置下发）
  //  - 历史消息不带该字段 → 用当前配置 show_human（否则关闭开关后，历史拒答卡仍会显示按钮）
  //  - 配置未加载完（support=null）时先不显示，避免"闪一下就消失"
  const cfgShowHuman = support ? !!support.show_human : false
  const showHuman = refused && (a?.suggest_human !== undefined ? !!a.suggest_human : cfgShowHuman)
  const rejectTitle = (support && (support.effective_reject_title || support.reject_title)) || DEFAULT_REJECT_TITLE
  const rejectHint = (support && (support.effective_reject_hint || support.reject_hint)) || DEFAULT_REJECT_HINT
  const hotline = (support && support.effective_hotline) || ''
  const [humanOpen, setHumanOpen] = useState(false)
  const [humanLoading, setHumanLoading] = useState(false)
  const openHuman = async () => {
    setHumanOpen(true)
    if (support) return
    setHumanLoading(true)
    setSupport(await loadSupport())
    setHumanLoading(false)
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
          <b>{rejectTitle}</b>
          <div className="hint">{rejectHint}</div>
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
