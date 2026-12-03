import React, { useEffect, useMemo, useState } from 'react'
import { api, auth } from '../api.js'
import { toastError } from '../toast.js'

export default function Admin() {
  const isAdmin = auth.role === 'admin'
  // PRD §2.2：客服「仅看统计」——只保留只读的数据统计与运营看板，
  // 命中测试/问答日志/用户管理/操作日志一律管理员可见
  const tabs = isAdmin
    ? [['stats', '数据统计'], ['ops', '运营看板'], ['debug', '命中测试'], ['logs', '问答日志'],
       ['users', '用户管理'], ['audit', '操作日志']]
    : [['stats', '数据统计'], ['ops', '运营看板']]
  const [tab, setTab] = useState(tabs[0][0])
  const [debugQ, setDebugQ] = useState('')
  return (
    <div>
      <div className="page-h"><h2>管理后台{!isAdmin && <span className="hint" style={{ marginLeft: 8 }}>（只读 · 客服）</span>}</h2></div>
      <div className="tabs" role="tablist">
        {tabs.map(([k, label]) => (
          /* 键盘可达：role=tab + tabIndex + Enter/Space 切换 */
          <div key={k} role="tab" tabIndex={0} aria-selected={tab === k}
            className={'tab' + (tab === k ? ' active' : '')}
            onClick={() => setTab(k)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setTab(k) }
            }}>{label}</div>
        ))}
      </div>
      {tab === 'stats' ? <StatsTab />
        : tab === 'ops' ? <OpsTab onRepro={isAdmin ? (q) => { setDebugQ(q); setTab('debug') } : null} />
          : tab === 'debug' ? <DebugTab initQ={debugQ} />
            : tab === 'logs' ? <LogsTab />
              : tab === 'audit' ? <AuditTab />
                : isAdmin ? <UsersTab /> : <StatsTab />}
    </div>
  )
}

/* ================= 统计 ================= */
const CARD_META = [
  ['qa_count', '问答量'], ['hit_rate', '命中率'], ['refuse_rate', '拒答率'], ['satisfaction', '满意度'],
]
const METRIC_LABEL = { qa_count: '问答量', hit_rate: '命中率', refuse_rate: '拒答率', satisfaction: '满意度' }

function StatsTab() {
  const [ov, setOv] = useState(null)
  const [metric, setMetric] = useState('qa_count')
  const [days, setDays] = useState(30)
  const [ser, setSer] = useState([])
  const [docs, setDocs] = useState([])

  const loadOv = async () => setOv(await api.get('/stats/overview'))
  useEffect(() => { loadOv().catch(() => {}) }, [])
  useEffect(() => {
    api.get('/stats/trend', { params: { metric, days } }).then((d) => setSer(d.series)).catch(() => {})
  }, [metric, days])
  useEffect(() => {
    api.get('/stats/documents', { params: { size: 100 } }).then((d) => setDocs(d.items)).catch(() => {})
  }, [])

  const pct = (v) => (v == null ? '—' : `${(v * 100).toFixed(1)}%`)
  return (
    <div>
      <div className="cards">
        {CARD_META.map(([k, label]) => (
          <div className="stat" key={k}>
            <div className="k">{label}</div>
            <div className="v">{k === 'qa_count' ? (ov?.[k]?.value ?? '—')
              : pct(ov?.[k]?.value)}</div>
            <div className="wow">较上周：{ov?.[k]?.wow ?? '暂无数据'}</div>
          </div>
        ))}
      </div>
      <div className="card" style={{ marginTop: 16 }}>
        <div className="row" style={{ justifyContent: 'space-between', marginBottom: 6 }}>
          <b>趋势</b>
          <div className="row">
            {Object.entries(METRIC_LABEL).map(([k, v]) => (
              <button key={k} className={'btn sm' + (metric === k ? ' primary' : '')} onClick={() => setMetric(k)}>{v}</button>
            ))}
            <select className="select" style={{ width: 80 }} value={days} onChange={(e) => setDays(Number(e.target.value))}>
              {[7, 30, 90].map((n) => <option key={n} value={n}>{n}天</option>)}
            </select>
          </div>
        </div>
        <LineChart data={ser} />
      </div>
      <div className="card">
        <b>文档使用情况</b>
        <table className="table" style={{ marginTop: 8 }}>
          <thead><tr><th>文档</th><th>知识块</th><th>被引用次数</th><th>最近使用</th><th>上传人</th></tr></thead>
          <tbody>
            {docs.map((d) => (
              <tr key={d.doc_id}>
                <td style={{ maxWidth: 300, wordBreak: 'break-all' }}>{d.file_name}</td>
                <td>{d.chunk_count}</td>
                <td><span className="badge">{d.use_count}</span></td>
                <td>{d.last_used_at ? String(d.last_used_at).slice(0, 19) : '从未使用'}</td>
                <td>{d.created_by_name || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!docs.length && <div className="empty">暂无数据</div>}
      </div>
    </div>
  )
}

function LineChart({ data }) {
  const pts = useMemo(() => {
    if (!data.length) return ''
    const W = 640, H = 170, P = 24
    const vals = data.map((d) => d.value)
    const mx = Math.max(...vals, 1)
    const x = (i) => P + (i * (W - P * 2)) / Math.max(data.length - 1, 1)
    const y = (v) => H - P - (v / mx) * (H - P * 2)
    return data.map((d, i) => `${x(i).toFixed(1)},${y(d.value).toFixed(1)}`).join(' ')
  }, [data])
  if (!data.length) return <div className="empty">暂无趋势数据</div>
  return (
    <svg viewBox="0 0 640 190" style={{ width: '100%', height: 'auto' }}>
      <polyline points={pts} fill="none" stroke="#6d5bd0" strokeWidth="2.2" strokeLinejoin="round" />
      {data.map((d, i) => (
        <g key={i}>
          {data.length <= 31 && <circle cx={Number(pts.split(' ')[i].split(',')[0])} cy={Number(pts.split(' ')[i].split(',')[1])} r="2.6" fill="#6d5bd0" />}
          {i % Math.ceil(data.length / 6) === 0 && (
            <text x={Number(pts.split(' ')[i].split(',')[0])} y="186" fontSize="10" fill="#8a8aa3" textAnchor="middle">{d.date.slice(5)}</text>
          )}
        </g>
      ))}
    </svg>
  )
}

/* ================= 用户管理 ================= */
const ROLE_LABEL = { admin: '企业管理员', cs: '客服', customer: '终端客户' }

function UsersTab() {
  const me = auth.user
  const [users, setUsers] = useState([])
  const [form, setForm] = useState({ username: '', password: '', role: 'customer' })
  const [err, setErr] = useState('')
  const load = async () => setUsers((await api.get('/users', { params: { size: 100 } })).items)
  useEffect(() => { load().catch(() => {}) }, [])

  const create = async () => {
    setErr('')
    try { await api.post('/users', form); setForm({ username: '', password: '', role: 'customer' }); load() }
    catch (e) { setErr(e.message) }
  }
  const setStatus = async (u, status) => {
    try { await api.put(`/users/${u.id}`, { status }); load() } catch (e) { toastError(e) }
  }
  const del = async (u) => {
    if (!confirm(`删除用户 ${u.username}？`)) return
    try { await api.delete(`/users/${u.id}`); load() } catch (e) { toastError(e) }
  }

  return (
    <div className="grid2">
      <div className="card">
        <h3 style={{ marginTop: 0 }}>新建用户</h3>
        <div className="field"><label>账号</label>
          <input className="input" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} /></div>
        <div className="field"><label>初始密码（≥6 位）</label>
          <input className="input" type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></div>
        <div className="field"><label>角色</label>
          <select className="select" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
            {Object.entries(ROLE_LABEL).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select></div>
        {err && <div style={{ color: 'var(--err)', marginBottom: 8 }}>{err}</div>}
        <button className="btn primary" onClick={create}>创建</button>
      </div>
      <div className="card" style={{ padding: 0 }}>
        <table className="table">
          <thead><tr><th>账号</th><th>角色</th><th>状态</th><th>创建时间</th><th>操作</th></tr></thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td>{u.username}{u.username === me?.username && <span className="hint">（我）</span>}</td>
                <td>{ROLE_LABEL[u.role] || u.role}</td>
                <td><span className={'badge ' + (u.status === 'active' ? 'ok' : 'idle')}>{u.status === 'active' ? '启用' : '禁用'}</span></td>
                <td className="hint">{String(u.created_at).slice(0, 10)}</td>
                <td>
                  {u.username !== me?.username && (
                    <>
                      <button className="btn sm" onClick={() => setStatus(u, u.status === 'active' ? 'disabled' : 'active')}>
                        {u.status === 'active' ? '禁用' : '启用'}</button>{' '}
                      <button className="btn sm danger" onClick={() => del(u)}>删除</button>
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

/* ================= 运营看板 ================= */
const pct = (v) => (v == null ? '—' : `${(v * 100).toFixed(1)}%`)

function OpsTab({ onRepro }) {
  const [days, setDays] = useState(7)
  const [d, setD] = useState(null)
  const load = async (n) => {
    const params = { days: n === 'all' ? 365 : n }      // "全部"以 365 天作为最大窗口
    setD(await api.get('/stats/ops', { params }))
  }
  useEffect(() => { load(days).catch(() => {}) }, [days])
  const s = d?.summary
  const Tops = ({ title, rows, tone }) => (
    <div className="card" style={{ flex: 1 }}>
      <b>{title}</b>
      <div style={{ marginTop: 6, fontSize: 13 }}>
        {rows?.length ? rows.map((r, i) => (
          <div key={i} className="row" style={{ gap: 6, padding: '3px 0', borderBottom: '1px solid var(--line)' }}>
            <span className="badge">{r.count}</span>
            <span style={{ flex: 1, wordBreak: 'break-all', cursor: onRepro ? 'pointer' : 'default', color: onRepro ? 'var(--brand)' : 'inherit' }}
              title={onRepro ? '在命中测试中复现' : undefined}
              onClick={() => onRepro?.(r.question)}>{r.question}</span>
          </div>
        )) : <div className="empty" style={{ padding: 16 }}>暂无数据</div>}
      </div>
    </div>
  )
  const cards = s ? [
    ['问答量', s.qa_total, null], ['AI 解决率', pct(s.solved_rate), `已解决 ${s.solved}`],
    ['拒答率', pct(s.refuse_rate), `拒答 ${s.refuse_count}`],
    ['引用回显兜底', s.fallback_count, '模型直答之外'], ['转人工提示', s.transfer_count, null],
    ['满意度', pct(s.satisfaction), `赞 ${s.like_count} / 踩 ${s.dislike_count}`],
    ['平均耗时', s.avg_latency_ms != null ? `${s.avg_latency_ms}ms` : '—', null],
  ] : []
  return (
    <div>
      <div className="row" style={{ justifyContent: 'space-between', marginBottom: 8 }}>
        <span className="hint">AI 解决率 = 模型直答且未拒答 ÷ 提问量；拒答/兜底/转人工均视为未解决</span>
        <select className="select" style={{ width: 130 }} value={String(days)}
          onChange={(e) => {
            const v = e.target.value
            setDays(v === 'all' ? 'all' : Number(v))
          }}>
          <option value="1">近 1 天</option>
          <option value="7">近 7 天</option>
          <option value="14">近 14 天</option>
          <option value="30">近 30 天</option>
          <option value="90">近 90 天</option>
          <option value="all">全部（近一年）</option>
        </select>
      </div>
      <div className="cards" style={{ gridTemplateColumns: 'repeat(4, 1fr)' }}>
        {cards.map(([k, v, sub], i) => (
          <div className="stat" key={i}><div className="k">{k}</div><div className="v">{v}</div>
            {sub && <div className="wow">{sub}</div>}</div>
        ))}
      </div>
      <div className="row" style={{ gap: 16, alignItems: 'stretch', marginTop: 16 }}>
        <Tops title="高频问题 Top" rows={d?.tops?.high_freq} tone="brand" onRepro={onRepro} />
        <Tops title="高拒答问题 Top" rows={d?.tops?.refused_top} onRepro={onRepro} />
        <Tops title="差评问题 Top" rows={d?.tops?.dislike_top} onRepro={onRepro} />
      </div>
      <div className="hint" style={{ marginTop: 8 }}>点击榜单问题可跳转到「命中测试」复现该问题的检索决策。</div>
    </div>
  )
}

/* ================= 命中测试 ================= */
function DebugTab({ initQ = '' }) {
  const [q, setQ] = useState(initQ)
  const [busy, setBusy] = useState(false)
  const [res, setRes] = useState(null)
  const [err, setErr] = useState('')
  useEffect(() => { if (initQ) { setQ(initQ); run(initQ) } }, [initQ])
  const run = async (query) => {
    const text = (query ?? q).trim()
    if (!text) return
    setBusy(true); setErr(''); setRes(null)
    try { setRes(await api.post('/debug/hit-test', { query: text })) }
    catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  const p = res?.params
  return (
    <div>
      <div className="row" style={{ gap: 8, marginBottom: 10 }}>
        <input className="input" style={{ flex: 1 }} placeholder="输入要测试的问题（例如：退货要满足什么条件？）"
          value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && run()} />
        <button className="btn primary" onClick={() => run()} disabled={busy}>{busy ? '检索中…' : '运行命中测试'}</button>
      </div>
      {err && <div style={{ color: 'var(--err)', marginBottom: 8 }}>{err}</div>}

      {res && (
        <div>
          <div className="card">
            <div className="row" style={{ flexWrap: 'wrap', gap: 6 }}>
              {res.refused
                ? <span className="badge err">已拒答（{res.reason || '低相似度'}）</span>
                : <span className="badge ok">放行</span>}
              <span className="badge-pill">向量Top1 {res.top1_vec ?? '—'}</span>
              <span className="badge-pill">词法Top1 {res.lex_top1 ?? '—'}</span>
              <span className="badge-pill">rerank {res.rerank_top != null ? res.rerank_top.toFixed(3) : '—'}</span>
              <span className="badge-pill">命中 {res.hit_count} 块</span>
              <span className="badge-pill">耗时 {res.elapsed}s</span>
              <span className="hint" style={{ marginLeft: 'auto' }}>
                参数：top_k={p?.top_k} · 阈值={p?.similarity_threshold} · rerank={p?.enable_rerank ? `候选${p?.rerank_top_k}` : '关'}
              </span>
            </div>
          </div>

          {res.doc_files?.length > 0 && (
            <div className="card" style={{ marginTop: 8 }}>
              <b>命中文档的文件级配置</b>
              {res.doc_files.map((f, i) => (
                <div key={i} className="hint" style={{ marginTop: 4 }}>
                  《{f.doc_name}》{f.file_params?.mode && ` · 档位 ${f.file_params.mode}`}
                  {f.has_prompt ? ' · 含文件提示词（将附加给模型）' : ' · 无提示词'}
                </div>
              ))}
            </div>
          )}

          <div style={{ marginTop: 8 }}>
            {res.hits.map((h, i) => (
              <div className="card" key={i} style={{ marginBottom: 6 }}>
                <div className="row" style={{ flexWrap: 'wrap', gap: 6 }}>
                  <b>{h.doc_name}</b>
                  <span className="badge-pill">{h.level === 'section' ? '章节级' : '条款级'}{h.clause_no ? ` · ${h.clause_no}` : ''}</span>
                  <span className="badge-pill">分 {h.score}</span>
                  <span className="hint">正文 {h.content_len} 字 · 注入上下文 {h.ctx_len} 字</span>
                </div>
                <div className="hint">{h.section_path}</div>
                <div style={{ whiteSpace: 'pre-wrap', fontSize: 12, color: '#55556e', marginTop: 4, maxHeight: 150, overflow: 'auto' }}>
                  {h.excerpt}{h.ctx_len > 260 ? '…' : ''}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

/* ================= 问答日志 ================= */
const MODE_LABEL = { llm: '模型直答', fallback: '引用回显' }
async function exportQa(params) {
  const q = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => { if (v !== '' && v != null) q.set(k, v) })
  const resp = await fetch(`/api/logs/qa/export?${q}`, { headers: { Authorization: `Bearer ${auth.token}` } })
  if (!resp.ok) return
  const blob = await resp.blob()
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob); a.download = `qa_logs_${Date.now()}.csv`; a.click()
  URL.revokeObjectURL(a.href)
}
function LogsTab() {
  const [f, setF] = useState({ keyword: '', refused: '', role: '', answered: '', range: '30' })
  const [items, setItems] = useState([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const load = async (pg) => {
    const d = await api.get('/logs/qa', { params: { page: pg, size: 20, ...rangeTo(f.range), ...f } })
    setItems(d.items); setTotal(d.total); setPage(pg)
  }
  useEffect(() => { load(1).catch(() => {}) }, [])
  const rangeTo = (r) => {
    if (!r || r === 'all') return {}
    const end = new Date().toISOString().slice(0, 10)
    const st = new Date(Date.now() - Number(r) * 86400000).toISOString().slice(0, 10)
    return { start: st, end }
  }
  const sel = (k) => ({ value: f[k], onChange: (e) => setF({ ...f, [k]: e.target.value }) })
  return (
    <div>
      <div className="card">
        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
          <input className="input" style={{ width: 220 }} placeholder="搜索问题/回答关键词…" value={f.keyword}
            onChange={(e) => setF({ ...f, keyword: e.target.value })} />
          <select className="select" style={{ width: 110 }} {...sel('range')}>
            <option value="7">近 7 天</option><option value="30">近 30 天</option>
            <option value="90">近 90 天</option><option value="all">全部</option>
          </select>
          <select className="select" style={{ width: 110 }} {...sel('role')}>
            <option value="">全部角色</option><option value="customer">终端客户</option>
            <option value="cs">客服</option><option value="admin">管理员</option>
          </select>
          <select className="select" style={{ width: 120 }} {...sel('refused')}>
            <option value="">全部</option><option value="1">仅拒答</option><option value="0">非拒答</option>
          </select>
          <select className="select" style={{ width: 130 }} {...sel('answered')}>
            <option value="">全部回答</option><option value="1">仅模型直答</option><option value="0">非直答</option>
          </select>
          <button className="btn primary" onClick={() => load(1)}>查询</button>
          <button className="btn" onClick={() => exportQa({ ...rangeTo(f.range), ...f }).catch(() => {})}>导出 CSV</button>
        </div>
        <div className="hint" style={{ marginTop: 6 }}>共 {total} 条问答（CSV 导出按当前筛选条件）</div>
      </div>
      <div className="card" style={{ padding: 0, marginTop: 8 }}>
        <table className="table">
          <thead><tr><th>时间</th><th>账号</th><th>问题</th><th>回答</th><th>状态</th><th>引用</th><th>耗时</th><th>反馈</th></tr></thead>
          <tbody>
            {items.map((r, i) => (
              <tr key={i}>
                <td className="hint" style={{ whiteSpace: 'nowrap' }}>{r.at}</td>
                <td>{r.username}</td>
                <td style={{ maxWidth: 240, wordBreak: 'break-all' }}>{r.question}</td>
                <td style={{ maxWidth: 320, wordBreak: 'break-all', color: '#55556e' }}>{r.answer_excerpt}{r.answer_excerpt && r.answer_excerpt.length >= 500 ? '…' : ''}</td>
                <td style={{ whiteSpace: 'nowrap' }}>
                  {r.refused ? <span className="badge err">拒答</span> : <span className="badge ok">已答</span>}{' '}
                  <span className="badge-pill">{MODE_LABEL[r.mode] || r.mode || '—'}</span>
                </td>
                <td>{r.mode === 'llm' ? (r.retrieved_count ?? '-') : '—'}</td>
                <td className="hint">{r.latency_ms != null ? `${r.latency_ms}ms` : '—'}</td>
                <td>{r.rating === 1 ? '👍' : r.rating === -1 ? '👎' : ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!items.length && <div className="empty">暂无符合条件的问答记录</div>}
        {total > 20 && (
          <div className="row" style={{ justifyContent: 'center', gap: 8, padding: 10 }}>
            <button className="btn sm" disabled={page <= 1} onClick={() => load(page - 1)}>上一页</button>
            <span className="hint">第 {page} / {Math.max(Math.ceil(total / 20), 1)} 页</span>
            <button className="btn sm" disabled={page * 20 >= total} onClick={() => load(page + 1)}>下一页</button>
          </div>
        )}
      </div>
    </div>
  )
}

/* ================= 操作日志（审计；仅管理员可见） =================
   记录后台操作：谁、何时、对哪个对象、做了什么、变更前后值。
   与「问答日志」区分——那里记用户提问，这里记**管理动作**（合规要求）。 */
const AUDIT_OBJ = {
  document: '文档', chunk: '知识块', config_llm: '模型配置',
  config_retrieval: '检索参数', config_support: '客服与转人工',
  sensitive_word: '敏感词库', user: '用户',
}
const AUDIT_ACT = {
  upload: '上传', create: '新建', update: '修改', delete: '删除',
  rebuild: '重建', retry: '重试', login: '登录', logout: '登出',
  login_failed: '登录失败',
}

function AuditTab() {
  const SIZE = 20
  const [f, setF] = useState({ actor: '', table_name: '', action: '', range: '30' })
  const [opts, setOpts] = useState({ tables: [], actions: [] })
  const [items, setItems] = useState([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const rangeTo = (r) => {
    if (!r || r === 'all') return {}
    const end = new Date().toISOString().slice(0, 10)
    const st = new Date(Date.now() - Number(r) * 86400000).toISOString().slice(0, 10)
    return { start: st, end }
  }
  const short = (s) => {
    const t = String(s || '').replace(/[{}']/g, '').replace(/, /g, ' · ').trim()
    return t.length > 80 ? t.slice(0, 80) + '…' : t
  }
  const fmtChange = (b, a) => {
    if (!b && !a) return '—'
    if (!b) return '新增：' + short(a)
    if (!a) return '删除：' + short(b)
    return short(b) + '  →  ' + short(a)
  }
  const load = async (pg) => {
    const d = await api.get('/logs/audit', { params: { page: pg, size: SIZE, ...rangeTo(f.range), ...f } })
    setItems(d.items); setTotal(d.total); setPage(pg)
  }
  useEffect(() => { load(1).catch(() => {}) }, [])
  useEffect(() => { api.get('/logs/audit/options').then(setOpts).catch(() => {}) }, [])
  const sel = (k) => ({ value: f[k], onChange: (e) => setF({ ...f, [k]: e.target.value }) })
  const maxPage = Math.max(1, Math.ceil(total / SIZE))
  return (
    <div>
      <div className="card">
        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
          <input className="input" style={{ width: 150 }} placeholder="操作人…" value={f.actor}
            onChange={(e) => setF({ ...f, actor: e.target.value })} />
          <select className="select" style={{ width: 140 }} {...sel('table_name')}>
            <option value="">全部对象</option>
            {opts.tables.map((t) => <option key={t} value={t}>{AUDIT_OBJ[t] || t}</option>)}
          </select>
          <select className="select" style={{ width: 120 }} {...sel('action')}>
            <option value="">全部动作</option>
            {opts.actions.map((a) => <option key={a} value={a}>{AUDIT_ACT[a] || a}</option>)}
          </select>
          <select className="select" style={{ width: 110 }} {...sel('range')}>
            <option value="7">近 7 天</option><option value="30">近 30 天</option>
            <option value="90">近 90 天</option><option value="all">全部</option>
          </select>
          <button className="btn primary" onClick={() => load(1)}>查询</button>
        </div>
        <div className="hint" style={{ marginTop: 6 }}>
          共 {total} 条操作记录（仅本企业；含变更前后值，用于合规追溯）
        </div>
      </div>
      <div className="card" style={{ padding: 0, marginTop: 8 }}>
        <table className="table">
          <thead><tr><th>时间</th><th>操作人</th><th>对象</th><th>动作</th><th>变更</th><th>IP</th></tr></thead>
          <tbody>
            {items.map((it) => (
              <tr key={it.id}>
                <td style={{ whiteSpace: 'nowrap' }}>{it.created_at}</td>
                <td>{it.actor || '—'}</td>
                <td>{AUDIT_OBJ[it.table_name] || it.table_name}{it.record_id ? ' #' + it.record_id : ''}</td>
                <td>{AUDIT_ACT[it.action] || it.action}</td>
                <td className="hint" style={{ maxWidth: 420 }}>{fmtChange(it.before, it.after)}</td>
                <td className="hint" style={{ whiteSpace: 'nowrap' }}>{it.ip || '—'}</td>
              </tr>
            ))}
            {!items.length && <tr><td colSpan={6} className="empty">暂无操作记录</td></tr>}
          </tbody>
        </table>
      </div>
      {total > SIZE && (
        <div className="row" style={{ marginTop: 10, gap: 8, justifyContent: 'flex-end', alignItems: 'center' }}>
          <span className="hint">第 {page} / {maxPage} 页</span>
          <button className="btn sm" disabled={page <= 1} onClick={() => load(page - 1)}>上一页</button>
          <button className="btn sm" disabled={page >= maxPage} onClick={() => load(page + 1)}>下一页</button>
        </div>
      )}
    </div>
  )
}
