import React, { useEffect, useMemo, useRef, useState } from 'react'
import { useOutletContext } from 'react-router-dom'
import { api, auth, chatStream } from '../api.js'
import { useSession } from '../contexts/SessionContext.jsx'
import AnswerBlock from '../components/AnswerBlock.jsx'
import { toastError } from '../toast.js'

const STAGE_TEXT = { retrieving: '检索知识库…' }

/* 会话回放归一化（V6.16 修复）
   后端落库/回放接口返回 role='assistant'，前端本地推送用 role='ai'；
   此前配对逻辑只认 'ai'，导致任何一次历史回放都把 AI 消息当成"还没回答"，
   整轮渲染成永久的「检索知识库…」。此处统一口径 + 配对改用防御式判断。 */
const normMsgs = (hist) => (hist || []).map((m) => ({
  ...m,
  role: m.role === 'user' ? 'user' : 'ai',
  citations: m.citations || [],
  latency: m.latency_ms != null ? m.latency_ms : m.latency,   // 回放接口字段名对齐本地
  mode: m.answer_mode != null ? m.answer_mode : m.mode,
}))
/* 未完成轮次的补拉节奏：每 3s 一次，最多 7 次（≈21s） */
const ORPHAN_POLL_MS = 3000
const ORPHAN_MAX_TRIES = 7

/* 常驻输入框（顶层组件，保证 type 稳定 → 输入时不重挂载、不丢焦点）
   两形态：空态居中放大 / 有内容贴底 */
function Composer({ value, onChange, onSend, busy, big }) {
  return (
    <div className={'spot-composer' + (big ? ' big' : '')}>
      <textarea
        placeholder="输入你的问题，如：七天无理由退换货怎么申请？（回车发送）"
        title="回车发送 / Shift+Enter 换行"
        aria-label="输入你的问题"
        value={value}
        rows={big ? 2 : 1}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); onSend() } }}
      />
      <button type="button" className="spot-send" onClick={onSend}
        disabled={busy || !value.trim()} aria-label="发送" title="发送（回车）">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
          strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M12 19V5" />
          <path d="M5 12l7-7 7 7" />
        </svg>
      </button>
    </div>
  )
}

/* 空态话题墙：按业务关键词把高频问题分组（纯前端、确定性，不依赖后端分类字段） */
const TOPIC_RULES = [
  { name: '售后与退换', keys: ['退', '售后', '保修', '维修', '质保', '发票', '换新', '三包'] },
  { name: '物流与配送', keys: ['物流', '发货', '快递', '配送', '到货', '运费', '签收', '送达', '多久'] },
  { name: '商品与规格', keys: ['参数', '规格', '尺寸', '型号', '材质', '适用', '容量', '功率', '功能', '使用', '怎么', '如何'] },
  { name: '账户与订单', keys: ['订单', '账号', '登录', '注册', '密码', '取消', '修改', '支付'] },
]

function groupTopics(list) {
  const groups = TOPIC_RULES.map((r) => ({ name: r.name, items: [] }))
  const other = { name: '其他常见问题', items: [] }
  for (const h of list) {
    const q = h.question || ''
    const i = TOPIC_RULES.findIndex((r) => r.keys.some((k) => q.includes(k)))
    ;(i >= 0 ? groups[i] : other).items.push(h)
  }
  return [...groups, other].filter((g) => g.items.length)
}

export default function Chat() {
  const { sid, refresh } = useSession()
  const { asideOpen = false, toggleAside } = useOutletContext() || {}   // 左栏开关（V6.17，由 Shell 提供）
  const [msgs, setMsgs] = useState([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [stage, setStage] = useState('')
  const [models, setModels] = useState([])
  const [hotQs, setHotQs] = useState([])
  const [tip, setTip] = useState('')
  const [rwBusy, setRwBusy] = useState(-1)
  /* 未完成轮次的状态：none=无 | polling=正在补拉 | gaveup=已放弃（显示终态+重新生成） */
  const [orphan, setOrphan] = useState('none')
  const canOps = ['admin', 'cs'].includes(auth.role)      // 角色分层：运营类操作仅客服/管理员
  const isAdmin = auth.role === 'admin'                  // 模型档位切换属配置管理，仅管理员
  const endRef = useRef(null)
  const blockRefs = useRef([])
  const tipTimer = useRef(null)
  const localStreaming = useRef(false)                    // 本端是否正在流式（避免与补拉互相干扰）
  const streamAbort = useRef(null)                        // 当前流式请求的取消句柄
  const sidRef = useRef(sid)                              // 当前会话 id（供流式回调判断是否已切走）
  useEffect(() => { sidRef.current = sid }, [sid])

  const push = (m) => setMsgs((prev) => [...prev, m])
  const patchLast = (fn) => setMsgs((prev) => prev.map((m, i) => (i === prev.length - 1 ? fn(m) : m)))
  const patchAt = (idx, fn) => setMsgs((prev) => prev.map((m, i) => (i === idx ? fn(m) : m)))

  const flash = (text) => {
    setTip(text)
    clearTimeout(tipTimer.current)
    tipTimer.current = setTimeout(() => setTip(''), 1800)
  }
  const copy = async (text, label = '已复制') => {
    try {
      await navigator.clipboard.writeText(text)
    } catch {
      const ta = document.createElement('textarea')
      ta.value = text; document.body.appendChild(ta); ta.select()
      document.execCommand('copy'); ta.remove()
    }
    flash(label)
  }

  useEffect(() => { api.get('/config/llm/options').then(setModels).catch(() => {}) }, [])
  useEffect(() => {
    api.get('/chat/hot-questions', { params: { limit: 6 } }).then((d) => setHotQs(d)).catch(() => {})
  }, [])

  useEffect(() => {
    if (!sid) return
    // 切会话：中止上一个会话仍在进行的流式请求，避免把增量写进新会话
    streamAbort.current?.abort()
    streamAbort.current = null
    setMsgs([])
    setOrphan('none')
    setStage('')
    let alive = true
    api.get(`/chat/sessions/${sid}`)
      .then((hist) => { if (alive) setMsgs(normMsgs(hist)) })
      .catch(() => { if (alive) setMsgs([]) })
    return () => { alive = false }          // 卸载/再切换后丢弃旧响应，避免覆盖新会话
  }, [sid])

  // 组件卸载：中止流式 + 清掉提示定时器（避免卸载后 setState）
  useEffect(() => () => {
    streamAbort.current?.abort()
    clearTimeout(tipTimer.current)
  }, [])

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth' }) }, [msgs, stage])

  const switchModel = async (e) => {
    const id = Number(e.target.value)
    if (!id) return
    try { await api.post(`/config/llm/${id}/activate`); await api.get('/config/llm/options').then(setModels) }
    catch (err) { toastError(err) }
  }

  const clearContext = async () => {
    if (!sid) return
    try {
      await api.post(`/chat/sessions/${sid}/clear-context`)
      setMsgs([])                        // 立即清空当前对话视图（与后端边界一致）
      flash('上下文已清空，已开启新一轮对话')
    } catch (e) { toastError(e) }
  }

  const send = async (preset) => {
    const q = (preset ?? input).trim()
    if (!q || busy || !sid) return
    const reqSid = sid                          // 绑定发起时的会话：切走后回调一律丢弃
    const ctrl = new AbortController()
    streamAbort.current = ctrl
    const alive = () => sidRef.current === reqSid && !ctrl.signal.aborted
    setInput(''); setBusy(true); setStage('retrieving')
    setOrphan('none')
    localStreaming.current = true
    push({ role: 'user', content: q })
    push({ role: 'ai', content: '', citations: [], streaming: true })
    try {
      await chatStream(reqSid, q, {
        onStage: (o) => { if (alive()) setStage(o.stage) },
        onCitations: (cits) => { if (alive()) patchLast((m) => ({ ...m, citations: cits })) },
        onDelta: (t) => { if (alive()) patchLast((m) => ({ ...m, content: m.content + t })) },
        onDone: (o) => {
          if (!alive()) return
          patchLast((m) => ({ ...m, streaming: false, is_refused: o.is_refused,
            reason: o.reason, message_id: o.message_id, latency: o.latency_ms,
            mode: o.answer_mode, used_rounds: o.used_rounds,
            suggest_human: o.suggest_human }))
          setStage('')
          // 刷新左栏：让自动命名后的标题、最后提问摘要、时间立刻反映出来（V6.17）
          refresh?.().catch?.(() => {})
        },
        onError: (o) => {
          if (!alive()) return
          patchLast((m) => ({ ...m, streaming: false, content: m.content || `⚠️ ${o.message || '出错了'}` }))
          setStage('')
        },
      }, 90000, 30000, ctrl.signal)
    } catch (e) {
      if (alive()) {
        patchLast((m) => ({ ...m, streaming: false, content: m.content || `⚠️ ${e.message}` }))
        setStage('')
      }
    } finally {
      if (streamAbort.current === ctrl) streamAbort.current = null
      localStreaming.current = false
      setBusy(false)
    }
  }

  const feedback = async (msg, idx, rating) => {
    if (!msg.message_id) return
    try {
      await api.post('/chat/feedback', { message_id: msg.message_id, rating })
      patchAt(idx, (m) => ({ ...m, fb: rating }))
      flash(rating === 1 ? '感谢反馈' : '已记录，我们会改进')
    } catch { /* ignore */ }
  }

  const copyWithSource = (m) => {
    const src = (m.citations || []).map((c, i) => `〔${i + 1}〕《${c.doc_name}》${c.section_path ? ' - ' + c.section_path : ''}`).join('\n')
    copy(m.content + (src ? `\n\n来源：\n${src}` : ''), '答案与来源已复制')
  }

  const toCsText = async (m, idx) => {
    setRwBusy(idx)
    try {
      const r = await api.post('/chat/rewrite', { text: m.content })
      patchAt(idx, (x) => ({ ...x, csText: r.text }))
    } catch (e) { toastError(e) } finally { setRwBusy(-1) }
  }

  // 追问建议：取本次命中的同文档章节（零 LLM 成本）
  const suggests = (m) => {
    const seen = new Set(); const out = []
    for (const c of m.citations || []) {
      const sec = String(c.section_path || '').split('/').pop()
      const key = c.doc_name + '|' + sec
      if (sec && !seen.has(key)) { seen.add(key); out.push(`《${c.doc_name}》的「${sec}」讲了什么？`) }
      if (out.length >= 3) break
    }
    return out
  }

  // 把平铺的 [user, ai, user, ai] 配成 [{qi, ai}]，供「每题一节」渲染
  // 防御式判断：不是 user 就是 AI（不再依赖后端字段字面量，避免再因命名差异回归）
  const rounds = useMemo(() => {
    const out = []
    msgs.forEach((m, i) => { if (m.role === 'user') out.push({ qi: i, ai: -1 }) })
    out.forEach((r, k) => {
      const stop = out[k + 1] ? out[k + 1].qi : msgs.length
      for (let j = r.qi + 1; j < stop; j++) { if (msgs[j].role !== 'user') { r.ai = j; break } }
    })
    return out
  }, [msgs])

  /* 未完成轮次（有提问无回答）自动补拉：覆盖"切页/刷新时答案尚未落库"的窗口 */
  const lastIncomplete = rounds.length > 0 && rounds[rounds.length - 1].ai < 0
  useEffect(() => {
    if (!sid || !lastIncomplete || localStreaming.current) return
    let tries = 0
    let alive = true
    setOrphan('polling')
    const timer = setInterval(async () => {
      tries += 1
      try {
        const hist = normMsgs(await api.get(`/chat/sessions/${sid}`))
        const qs = hist.filter((m) => m.role === 'user').length
        const as = hist.filter((m) => m.role !== 'user').length
        if (as >= qs && as > 0) {            // 答案已补齐
          if (alive) { setMsgs(hist); setOrphan('none') }
          clearInterval(timer)
          return
        }
      } catch { /* 忽略，继续重试 */ }
      if (tries >= ORPHAN_MAX_TRIES) { clearInterval(timer); if (alive) setOrphan('gaveup') }
    }, ORPHAN_POLL_MS)
    return () => { alive = false; clearInterval(timer) }
    // 不依赖 msgs.length：否则每次增量/补拉都会重建 interval 并把 tries 计数清零（永不放弃）
  }, [sid, lastIncomplete])

  const histTicks = useMemo(
    () => rounds.map((r, i) => ({ i, text: String(msgs[r.qi]?.content || '').slice(0, 20) })),
    [rounds, msgs],
  )
  const topicGroups = useMemo(() => groupTopics(hotQs), [hotQs])
  const active = models.find((m) => m.is_active)
  const empty = rounds.length === 0

  const scrollToRound = (i) => blockRefs.current[i]?.scrollIntoView({ behavior: 'smooth', block: 'start' })

  return (
    <div className="spot-wrap">
      {tip && <div className="toast-top">{tip}</div>}
      <div className="spot-col">
        <div className="chat-head">
          <div className="head-l">
            <b>智能问答</b>
            {!asideOpen && (
              /* 有文字标签，避免只显示一个「☰」让人找不到会话历史入口 */
              <button type="button" className="btn sm sess-toggle" onClick={toggleAside}
                title="展开会话栏（查看历史会话）" aria-label="展开会话栏">
                <span aria-hidden="true">☰</span> 会话历史
              </button>
            )}
            {sid && canOps && (
              <a className="opchip" onClick={clearContext}
                 title="清空当前对话，此后提问不再参考之前的对话（历史仍保留在问答日志中）">清空上下文</a>
            )}
          </div>
          <div className="head-r">
            {models.length > 0 && (
              <span className="row" style={{ gap: 6 }}>
                <span className="hint">模型：</span>
                {isAdmin
                  ? <select className="select" style={{ width: 'auto', padding: '3px 8px' }}
                      value={active?.id || ''} onChange={switchModel}
                      title="仅管理员可切换模型档位">
                      {models.map((m) => (
                        <option key={m.id} value={m.id}>{m.name}{m.is_active ? ' ✓' : ''}</option>
                      ))}
                    </select>
                  : <span className="badge-pill" title="模型档位由管理员维护">{active?.name || '默认'}</span>}
              </span>
            )}
          </div>
        </div>

        {rounds.length > 1 && (
          <div className="hist-band" title="本会话时间带：点击跳转到该轮">
            {histTicks.map((t) => (
              <button key={t.i} type="button" className="tick" onClick={() => scrollToRound(t.i)}>{t.text}</button>
            ))}
          </div>
        )}

        {empty ? (
          <div className="spot-scroll spot-empty-wrap">
            <div className="spot-empty">
              <h1 className="spot-title">问点什么？</h1>
              <p className="spot-sub">基于企业知识库作答，每个答案都可溯源到原文</p>
              <Composer big value={input} onChange={setInput} onSend={() => send()} busy={busy} />
              {topicGroups.length > 0 && (
                <div className="topic-wall">
                  {topicGroups.map((g) => (
                    <div key={g.name} className="topic-group">
                      <div className="topic-name">{g.name}</div>
                      {g.items.map((h, k) => (
                        <button key={k} type="button" className="topic-item"
                          onClick={() => send(h.question)} title={`被问过 ${h.count} 次`}>
                          {h.question}
                        </button>
                      ))}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        ) : (
          <>
            <div className="spot-scroll">
              {rounds.map((r, i) => (
                <div key={i} ref={(el) => { blockRefs.current[i] = el }}>
                  <AnswerBlock
                    q={msgs[r.qi]}
                    a={r.ai >= 0 ? msgs[r.ai] : null}
                    canOps={canOps}
                    onCopy={copy}
                    onCopyWithSource={copyWithSource}
                    onRewrite={() => toCsText(msgs[r.ai], r.ai)}
                    rwBusy={rwBusy === r.ai}
                    onFeedback={(rating) => feedback(msgs[r.ai], r.ai, rating)}
                    suggests={r.ai >= 0 ? suggests(msgs[r.ai]) : []}
                    onSend={send}
                    pending={r.ai < 0 && orphan === 'polling'}
                    onRetry={() => send(msgs[r.qi]?.content || '')}
                  />
                </div>
              ))}
              <div ref={endRef} />
            </div>
            <div className="spot-foot">
              {stage && <div className="stagebar">{STAGE_TEXT[stage] || stage}</div>}
              <Composer value={input} onChange={setInput} onSend={() => send()} busy={busy} />
            </div>
          </>
        )}
      </div>
    </div>
  )
}
