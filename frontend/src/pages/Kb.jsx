import React, { useCallback, useEffect, useRef, useState } from 'react'
import { api, auth, fmtSize } from '../api.js'
import { toastError } from '../toast.js'

const STATUS = { pending: ['idle', '排队中'], processing: ['warn', '处理中'], completed: ['ok', '已完成'], failed: ['err', '失败'] }

// 划分档位 → 分块数值（用户改高级值即切到 custom）
const TIERS = {
  fine:     { chunk_size: 256, overlap: 32, parent_chunk_size: 1024, label: '细' },
  standard: { chunk_size: 512, overlap: 64, parent_chunk_size: 1536, label: '标准' },
  coarse:   { chunk_size: 1024, overlap: 96, parent_chunk_size: 3072, label: '粗' },
}
const tierLabel = (m) => (TIERS[m]?.label) || { fine: '细', standard: '标准', coarse: '粗' }[m] || '自定义'

// 帮助提示文案（问号悬停：参数是什么 + 对文件有什么影响）
const H = {
  tier: { t: '按什么程度划分', d: '决定文档被切成的块大小：细＝块小、检索更精准但单条上下文偏短；粗＝块大、上下文完整但单条可能混入无关内容。不熟悉时保持「标准」即可。' },
  chunk: { t: '块大小 chunk_size', d: '检索的基本单元长度（字符）。越小单元越聚焦，越大单条信息越全。默认 512；法规/长文件建议适当调大。' },
  overlap: { t: '重叠 overlap', d: '相邻块之间保留的重复文字，避免关键句恰好被切断在边界。默认 64；语法密集的文档可加大到 128。' },
  parent: { t: '父块大小 parent_chunk_size', d: '回答时模型参考的整段上下文上限。默认 1536；条款/章节较长的大文件建议调大，保证“看完整一句话再答”。' },
  prompt: { t: '该文件的提示词', d: '当回答命中这份文件时，附加给模型的作答偏好。例如：这是《退货政策》，引用请给出条款号。多文件命中时最多叠加 3 条。' },
}
const Tip = ({ h }) => (
  <span className="qmark" tabIndex={0} role="tooltip" aria-label={h.t}>?
    <span className="tip"><b>{h.t}</b>{h.d}</span>
  </span>
)

const NEW_FORM = { doc_id: null, file_name: '', files: [], tier: 'global', chunk_size: 512, overlap: 64, parent_chunk_size: 1536, prompt: '', adv: false }

export default function Kb() {
  const [docs, setDocs] = useState([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(20)
  const [kw, setKw] = useState('')
  const [uploading, setUploading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [taskOf, setTaskOf] = useState({})
  const [openId, setOpenId] = useState(null)
  const [chunks, setChunks] = useState([])
  const [form, setForm] = useState({ ...NEW_FORM })
  const [msg, setMsg] = useState('')
  const [selId, setSelId] = useState(null)
  const [toast, setToast] = useState(null)      // 顶部状态提示（上传/处理/完成）
  const [flash, setFlash] = useState([])        // 新上传文档 id：滚动定位 + 高亮
  const poll = useRef({})
  const isAdmin = auth.role === 'admin'

  const load = useCallback(async () => {
    const d = await api.get('/kb', { params: { keyword: kw || undefined, page, size } })
    setDocs(d.items); setTotal(d.total)
    return d.items
  }, [kw, page, size])

  useEffect(() => { load().catch(() => {}) }, [load])

  // 当前页超出范围（如删除后页数减少）→ 自动回退到最后一页
  const maxPage = Math.max(1, Math.ceil(total / size))
  useEffect(() => { if (page > maxPage) setPage(maxPage) }, [page, maxPage])

  const trackTask = useCallback(async (docId, taskId, after) => {
    poll.current[docId] = true
    while (poll.current[docId]) {
      try {
        const t = await api.get(`/tasks/${taskId}`)
        setTaskOf((m) => ({ ...m, [docId]: t }))
        if (t.status === 'completed' || t.status === 'failed') {
          delete poll.current[docId]
          after?.()
          load()
          return
        }
      } catch { delete poll.current[docId]; load(); return }
      await new Promise((r) => setTimeout(r, 1200))
    }
  }, [load])

  useEffect(() => () => { poll.current = {} }, [])

  // 新上传文档：滚动到该行并高亮 3 秒（解决"上传后看不到"）
  useEffect(() => {
    if (!flash.length) return
    const t = setTimeout(() => {
      document.querySelector('.kbrow.flash')?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    }, 150)
    const t2 = setTimeout(() => setFlash([]), 3000)
    return () => { clearTimeout(t); clearTimeout(t2) }
  }, [flash])

  // ---------- 表单动作 ----------
  const applyTier = (tier) => {
    const v = TIERS[tier]
    setForm((f) => (v
      ? { ...f, tier, chunk_size: v.chunk_size, overlap: v.overlap, parent_chunk_size: v.parent_chunk_size }
      : { ...f, tier }))
  }
  const setNum = (k) => (e) => {
    const n = Math.max(0, Math.round(Number(e.target.value) || 0))
    setForm((f) => ({ ...f, [k]: n, tier: 'custom' }))
  }
  const onPickFile = (e) => {
    const files = Array.from(e.target.files || [])
    if (!files.length) return
    // 选择文件即切换为「新建」模式：编辑态下选新文件 → 覆盖当前编辑，改为上传新文件
    setForm((f) => ({ ...f, doc_id: null, files,
      file_name: files.length === 1 ? files[0].name : `${files.length} 个文件` }))
    setSelId(null)
    setMsg('')
    setToast({ type: 'info', text: `已选择 ${files.length} 个文件，点「上传」开始（将应用左侧当前参数）` })
    e.target.value = ''
  }

  // 表单 → 后端 params（JSON）。跟随全局且无提示词 → null（完全用配置中心默认）
  const payload = () => {
    const p = { mode: form.tier, prompt: form.prompt.trim() }
    if (form.tier !== 'global') {
      p.chunk_size = form.chunk_size
      p.overlap = form.overlap
      p.parent_chunk_size = form.parent_chunk_size
    }
    const hasNum = form.tier !== 'global'
    const hasPrompt = !!form.prompt.trim()
    return (hasNum || hasPrompt) ? p : null
  }

  const reset = () => { setForm({ ...NEW_FORM }); setMsg(''); setSelId(null) }

  const selectDoc = async (d) => {
    setSelId(d.doc_id)
    if (openId) setOpenId(null)
    setMsg('')
    if (!isAdmin) return                     // 只读角色仅能查看列表
    try {
      const full = await api.get(`/kb/${d.doc_id}`)
      const p = full.params || {}
      const tier = TIERS[p.mode] ? p.mode : 'global'
      setForm({
        doc_id: d.doc_id, file_name: d.file_name, files: [], tier,
        chunk_size: p.chunk_size || TIERS.standard.chunk_size,
        overlap: p.overlap || TIERS.standard.overlap,
        parent_chunk_size: p.parent_chunk_size || TIERS.standard.parent_chunk_size,
        prompt: p.prompt || '', adv: false,
      })
    } catch (e) {
      setSelId(null)                       // 取详情失败就退出编辑态，避免拿着半截参数提交
      toastError(e)
    }
  }

  const save = async () => {
    setMsg('')
    const p = payload()
    try {
      if (form.doc_id) {                       // 编辑既有文件：保存参数 → 触发重建
        setSaving(true)
        const r = await api.put(`/kb/${form.doc_id}/params`, { params: p })
        trackTask(form.doc_id, r.task_id)
        setMsg('已保存，正在按新配置重建该文件…')
      } else {                                 // 新增：上传文件（应用当前参数）
        if (!form.files.length) { setMsg('请先选择要上传的文件'); return }
        setUploading(true)
        setToast({ type: 'info', text: '正在上传…' })
        const fd = new FormData()
        form.files.forEach((f) => fd.append('files', f))
        if (p) fd.append('params', JSON.stringify(p))
        const r = await api.post('/kb/upload', fd)
        const jobs = r.docs.filter((d) => d.status === 'pending')
        const dup = r.docs.filter((d) => d.status === 'skipped')
        jobs.forEach((d) => trackTask(d.doc_id, d.task_id))
        setPage(1)                                       // 新文档 id 最大 → 必在第 1 页
        await load()                                     // 立即刷新，新文档马上出现在列表
        setFlash(jobs.map((d) => d.doc_id))              // 滚动定位 + 高亮
        setToast(jobs.length
          ? { type: 'ok', text: `已上传 ${jobs.length} 个文件，正在解析入库…${dup.length ? `（${dup.length} 个重复已跳过）` : ''}` }
          : { type: 'warn', text: dup.length ? '所选文件均已存在，已跳过' : '上传未生成处理任务，请重试' })
        if (jobs.length) {
          reset()
          setTimeout(() => { load().catch(() => {}) }, 2000)   // 兜底：2 秒后再刷一次
        }
      }
    } catch (e) { setMsg(e.message) } finally { setSaving(false); setUploading(false) }
  }

  // ---------- 文档操作 ----------
  const delDoc = async (id) => {
    if (!confirm('删除该文档及其全部知识块并重建索引？')) return
    try { await api.delete(`/kb/${id}`); if (selId === id) reset(); load() } catch (err) { toastError(err) }
  }
  const retry = async (id) => {
    try { const r = await api.post(`/kb/${id}/retry`); trackTask(id, r.task_id); load() } catch (err) { toastError(err) }
  }
  const toggleChunks = async (id, ev) => {
    ev.stopPropagation()
    if (openId === id) { setOpenId(null); return }
    setOpenId(id)
    try {
      const r = await api.get(`/kb/${id}/chunks`, { params: { size: 500 } })
      setChunks(r.items)
    } catch (e) {
      setOpenId(null)                      // 拉取失败就收起，避免出现空白的展开区
      setChunks([])
      toastError(e)
    }
  }

  const editing = !!form.doc_id
  const busy = uploading || saving
  const st = (d) => {
    const s = d.status
    const t = taskOf[d.doc_id]
    const [cls, txt] = STATUS[s] || ['idle', s]
    const shown = t && !['completed', 'failed'].includes(t.status) ? t : null
    return { cls, txt, shown }
  }

  return (
    <div>
      <div className="page-h"><h2>知识库（{total}）</h2></div>
      <div className="kb-wrap">
        {isAdmin && (
          <div className="card kb-left" style={{ alignSelf: 'flex-start' }}>
            <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center' }}>
              <h3 style={{ marginTop: 0, fontSize: 15, marginBottom: 0 }}>
                {editing ? `配置：${form.file_name}` : '上传并配置文档'}
              </h3>
              <button className="btn sm" onClick={() => document.getElementById('kbfile').click()}
                disabled={busy}>＋ 上传文件</button>
            </div>
            <input type="file" multiple accept=".pdf,.docx,.md,.txt" id="kbfile" hidden
              onChange={onPickFile} />

            {toast && <div className={'toast ' + toast.type} style={{ marginTop: 10 }}>{toast.text}</div>}

            <div className="field" style={{ marginTop: 10 }}>
              <label>待上传文件<span className="hint">（pdf/docx/md/txt，可多选；编辑态选择文件会切换为上传新文件）</span></label>
              {form.files.length
                ? <div className="hintdot">✓ {form.files.map((f) => f.name).join('、')}</div>
                : <div className="hintdot">{editing ? '当前为编辑模式；选择文件即可切换为上传新文件' : '尚未选择文件'}</div>}
            </div>

            <div className="field">
              <label>按什么程度划分<Tip h={H.tier} /></label>
              <span className="seg">
                <button className={form.tier === 'global' ? 'on' : ''} onClick={() => applyTier('global')}>跟随全局</button>
                {['fine', 'standard', 'coarse'].map((k) => (
                  <button key={k} className={form.tier === k ? 'on' : ''} onClick={() => applyTier(k)}>
                    {TIERS[k].label}
                  </button>
                ))}
              </span>
              {form.tier !== 'global'
                ? <div className="hintdot">当前数值：块 {form.chunk_size} · 重叠 {form.overlap} · 父块 {form.parent_chunk_size}</div>
                : <div className="hintdot">使用配置中心里的全局分块参数；可在下方「高级」单独指定</div>}
            </div>

            <div className="field">
              <div className="row" style={{ justifyContent: 'space-between' }}>
                <label style={{ margin: 0 }}>高级参数<Tip h={H.chunk} /></label>
                <a style={{ fontSize: 12, color: 'var(--brand)', cursor: 'pointer' }}
                  onClick={() => setForm((f) => ({ ...f, adv: !f.adv }))}>
                  {form.adv ? '收起 ▲' : '展开 ▼'}
                </a>
              </div>
              {form.adv && (
                <div className="grid2" style={{ marginTop: 8 }}>
                  <div className="field"><label>块大小<Tip h={H.chunk} /></label>
                    <input className="input" type="number" min="64" step="64"
                      value={form.chunk_size} onChange={setNum('chunk_size')} /></div>
                  <div className="field"><label>重叠<Tip h={H.overlap} /></label>
                    <input className="input" type="number" min="0" step="16"
                      value={form.overlap} onChange={setNum('overlap')} /></div>
                  <div className="field" style={{ gridColumn: '1 / -1' }}><label>父块大小<Tip h={H.parent} /></label>
                    <input className="input" type="number" min="512" step="256"
                      value={form.parent_chunk_size} onChange={setNum('parent_chunk_size')} /></div>
                </div>
              )}
            </div>

            <div className="field">
              <label>该文件的提示词<Tip h={H.prompt} /></label>
              <textarea className="area" placeholder="可选。例如：这是《售后服务政策》，涉及期限请引用条款原文，并优先给出对用户有利的解释。"
                value={form.prompt} onChange={(e) => setForm((f) => ({ ...f, prompt: e.target.value }))} />
            </div>

            <div className="row" style={{ gap: 8 }}>
              <button className="btn primary" onClick={save} disabled={busy}>
                {editing ? (busy ? '保存中…' : '保存并重建该文件') : (busy ? '上传中…' : '上传')}
              </button>
              <button className="btn" onClick={reset} disabled={busy}>取消</button>
              {editing && <span className="hint" style={{ marginLeft: 'auto' }}>保存后按新配置重建该文件</span>}
            </div>
            {msg && <div className="hint" style={{ marginTop: 10, color: msg.includes('失败') || msg.includes('请') ? 'var(--err)' : 'var(--ok)' }}>{msg}</div>}
            {busy && <div className="hintdot">处理中（解析 → 分块 → 向量化），请稍候…</div>}
          </div>
        )}

        <div className="kb-right card" style={isAdmin ? { padding: 0, overflow: 'auto' } : undefined}>
          <div className="row" style={isAdmin ? { padding: '12px 14px', margin: 0 } : { padding: '12px 14px', margin: 0, justifyContent: 'space-between' }}>
            <span className="hint">{isAdmin ? '点击右侧文件，可在左侧配置它的划分参数与提示词' : '知识库只读（配置由管理员维护）'}</span>
            <input className="input" style={{ width: 200, marginLeft: 'auto' }} placeholder="搜索文件名…"
              value={kw} onChange={(e) => { setKw(e.target.value); setPage(1) }} />
          </div>
          <table className="table">
            <thead><tr><th>#</th><th>文件名</th><th>类型</th><th>状态</th><th>知识块</th><th>参数</th><th>操作</th></tr></thead>
            <tbody>
              {docs.map((d) => {
                const { cls, txt, shown } = st(d)
                const ptag = d.params
                  ? <>{tierLabel(d.params.mode)} · {d.params.prompt ? '含提示词' : '参数'}
                      {d.params.mode !== 'global' && <span className="badge warn" style={{ marginLeft: 6 }}>自定义</span>}</>
                  : <span className="hint">跟随全局</span>
                return (
                  <React.Fragment key={d.doc_id}>
                    <tr className={'kbrow' + (selId === d.doc_id ? ' sel' : '')
                      + (flash.includes(d.doc_id) ? ' flash' : '')}
                        tabIndex={isAdmin ? 0 : undefined}
                        role={isAdmin ? 'button' : undefined}
                        aria-selected={isAdmin ? selId === d.doc_id : undefined}
                        onClick={() => selectDoc(d)}
                        onKeyDown={(e) => {
                          if (!isAdmin) return
                          if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); selectDoc(d) }
                        }}
                        title={isAdmin ? '点击配置该文件（回车同效）' : undefined}>
                      <td className="mono">{d.doc_id}</td>
                      <td style={{ maxWidth: 240, wordBreak: 'break-all' }}>{d.file_name}</td>
                      <td>{d.file_type}</td>
                      <td><span className={`badge ${cls}`}>{txt}</span>
                        {shown && <span className="hint"> {shown.stage} {shown.progress}%</span>}</td>
                      <td>{d.chunk_count}{d.error_msg ? <span className="hint">（{d.error_msg}）</span> : ''}</td>
                      <td>{ptag}</td>
                      <td onClick={(e) => e.stopPropagation()}>
                        <button className="btn sm" onClick={(ev) => toggleChunks(d.doc_id, ev)}>块</button>{' '}
                        {st(d).cls === 'err' && <button className="btn sm" onClick={() => retry(d.doc_id)}>重试</button>}{' '}
                        {isAdmin && <button className="btn sm danger" onClick={() => delDoc(d.doc_id)}>删除</button>}
                      </td>
                    </tr>
                    {openId === d.doc_id && (
                      <tr><td colSpan={7}>
                        <div style={{ maxHeight: 280, overflow: 'auto', background: '#fafaff', padding: 8, borderRadius: 8 }}>
                          {chunks.length ? chunks.map((c) => (
                            <div key={c.chunk_id} style={{ marginBottom: 6, fontSize: 12 }}>
                              <span className="badge-pill">{c.level || (c.parent_id ? '子块' : '父块')} #{c.chunk_id}{c.clause_no ? ` · ${c.clause_no}` : ''}</span>
                              <span className="hint">{c.section_path}</span>
                              <div style={{ color: '#55556e', marginTop: 2 }}>
                                {String(c.content).slice(0, 120)}{String(c.content).length > 120 ? '…' : ''}
                              </div>
                            </div>
                          )) : <div className="empty">该文档暂无知识块</div>}
                        </div>
                      </td></tr>
                    )}
                  </React.Fragment>
                )
              })}
            </tbody>
          </table>
          {total > 0 && (
            <div className="pager">
              <span className="hint">共 {total} 条 · 第 {page} / {maxPage} 页</span>
              <span className="pager-ops">
                <select className="input pager-size" value={size}
                  onChange={(e) => { setSize(Number(e.target.value)); setPage(1) }}>
                  {[10, 20, 50, 100].map((n) => <option key={n} value={n}>{n} 条/页</option>)}
                </select>
                <button className="btn sm" disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}>上一页</button>
                <button className="btn sm" disabled={page >= maxPage}
                  onClick={() => setPage((p) => Math.min(maxPage, p + 1))}>下一页</button>
              </span>
            </div>
          )}
          {!docs.length && <div className="empty">暂无文档，点击左侧上传开始构建知识库</div>}
        </div>
      </div>
    </div>
  )
}
