import React, { useEffect, useState } from 'react'
import { api, auth } from '../api.js'

export default function Config() {
  const [tab, setTab] = useState('llm')
  const isAdmin = auth.role === 'admin'
  return (
    <div>
      <div className="page-h"><h2>配置中心</h2></div>
      <div className="tabs">
        <div className={'tab' + (tab === 'llm' ? ' active' : '')} onClick={() => setTab('llm')}>模型配置（共享）</div>
        {isAdmin && <div className={'tab' + (tab === 'retrieval' ? ' active' : '')} onClick={() => setTab('retrieval')}>分块与检索参数</div>}
        <div className={'tab' + (tab === 'sensitive' ? ' active' : '')} onClick={() => setTab('sensitive')}>敏感词库</div>
      </div>
      {tab === 'llm' && <LlmMulti />}
      {tab === 'retrieval' && isAdmin && <RetrievalForm />}
      {tab === 'sensitive' && <SensitiveWords />}
    </div>
  )
}

/* ================= 多模型管理 ================= */
const EMPTY = { id: null, name: '', api_base: '', api_key: '', model_name: '', temperature: 0.3, _clearKey: false, _showKey: false }
const PROVIDERS = [           // 按 api_base 命中预填 model_name（仅在 model_name 为空/默认值时覆盖）
  { key: 'api.deepseek.com', model: 'deepseek-chat', note: 'DeepSeek' },
  { key: 'dashscope.aliyuncs.com', model: 'qwen-turbo', note: '通义千问' },
  { key: 'api.openai.com', model: 'gpt-3.5-turbo', note: 'OpenAI' },
  { key: 'anthropic.com', model: 'claude-3-haiku-20240307', note: 'Anthropic' },
  { key: 'api.moonshot.cn', model: 'moonshot-v1-8k', note: '月之暗面' },
  { key: 'open.bigmodel.cn', model: 'glm-4-flash', note: '智谱' },
]
const ERR = {
  3003: { label: '上游错误', advice: '检查 API Base 网络连通性 / 端点路径' },
  3004: { label: '限流',     advice: '稍后重试，或换一个 API Key' },
  3005: { label: '鉴权失败', advice: '检查 API Key 是否正确（前缀 sk- 且无多余空格）' },
  3006: { label: '模型不存在', advice: '检查模型名称拼写，或确认账号有该模型访问权' },
}

function LlmMulti() {
  const [items, setItems] = useState([])
  const [form, setForm] = useState(null)
  const [testR, setTestR] = useState({})        // id -> 'ing' | {ok,latency_ms} | {err,code}
  const [err, setErr] = useState('')
  const [showAll, setShowAll] = useState(false)

  const load = async () => setItems((await api.get('/config/llm')).items)
  useEffect(() => { load().catch((e) => setErr(e.message)) }, [])

  const active = items.find((i) => i.is_active)
  const startEdit = (it) => setForm(it ? { ...it, api_key: '', _clearKey: false, _showKey: false } : { ...EMPTY })
  const set = (k) => (e) => {
    const v = e?.target?.value
    if (k === 'api_base') {
      const baseMatch = PROVIDERS.find((p) => v.includes(p.key))
      setForm((f) => {
        // 仅当 model_name 为空或等于已知默认值时才预填
        const pre = !f.model_name || PROVIDERS.some((p) => p.model === f.model_name)
        return { ...f, api_base: v, model_name: pre && baseMatch ? baseMatch.model : f.model_name }
      })
    } else {
      setForm((f) => ({ ...f, [k]: k === 'temperature' ? Number(v) : v }))
    }
  }

  const save = async () => {
    setErr('')
    if (!form.name?.trim()) { setErr('请填写配置名称'); return }
    const body = { name: form.name, api_base: form.api_base, model_name: form.model_name,
                   temperature: form.temperature, clear_key: !!form._clearKey }
    if (form.api_key) body.api_key = form.api_key
    try {
      if (form.id) await api.put(`/config/llm/${form.id}`, body)
      else await api.post('/config/llm', body)
      setForm(null); load()
    } catch (e) { setErr(e.message) }
  }

  // 表单内「测试连接」：先按表单值保存（覆盖），再调 /test
  const testFromForm = async () => {
    setErr('')
    if (!form.name?.trim()) { setErr('请先填写名称'); return }
    const body = { name: form.name, api_base: form.api_base, model_name: form.model_name,
                   temperature: form.temperature, clear_key: !!form._clearKey }
    if (form.api_key) body.api_key = form.api_key
    let cid = form.id
    try {
      if (cid) await api.put(`/config/llm/${cid}`, body)
      else {
        const r = await api.post('/config/llm', body)
        cid = r.id
        setForm((f) => ({ ...f, id: cid }))  // 保存后让后续测试也有 id
      }
      setTestR((m) => ({ ...m, [cid]: 'ing' }))
      const t = await api.post(`/config/llm/${cid}/test`)
      setTestR((m) => ({ ...m, [cid]: { ok: true, latency_ms: t.latency_ms, code: 0 } }))
      load()
    } catch (e) {
      setTestR((m) => ({ ...m, [cid]: { err: e.message, code: e.code } }))
    }
  }

  const activate = async (id) => { try { await api.post(`/config/llm/${id}/activate`); load() } catch (e) { alert(e.message) } }
  const remove = async (it) => {
    if (!confirm(`删除模型「${it.name}」？${it.is_active ? '（当前激活，删除后自动启用其他模型）' : ''}`)) return
    try { await api.delete(`/config/llm/${it.id}`); load() } catch (e) { alert(e.message) }
  }
  const test = async (it) => {
    setTestR((m) => ({ ...m, [it.id]: 'ing' }))
    try {
      const r = await api.post(`/config/llm/${it.id}/test`)
      setTestR((m) => ({ ...m, [it.id]: { ok: true, latency_ms: r.latency_ms, code: 0 } }))
    } catch (e) {
      setTestR((m) => ({ ...m, [it.id]: { err: e.message, code: e.code } }))
    }
  }

  const TestResult = ({ t }) => {
    if (!t) return null
    if (t === 'ing') return <div className="test-result ing">⟳ 测试中…</div>
    if (t.ok) return <div className="test-result ok">✓ 连通，延迟 <b>{t.latency_ms}ms</b></div>
    const meta = ERR[t.code] || { label: '测试失败', advice: '检查 API 配置' }
    return (
      <div className="test-result err">
        <div><b>✗ {meta.label}</b> <span className="hint">（错误码 {t.code}）</span></div>
        <div style={{ marginTop: 4 }}>{t.err}</div>
        <div className="hint" style={{ marginTop: 4 }}>建议：{meta.advice}</div>
      </div>
    )
  }

  return (
    <div>
      <div className="card" style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '12px 18px' }}>
        {active
          ? <><span className="badge ok">当前生效</span><b>{active.name}</b>
              <span className="badge" style={{ marginLeft: 6 }}>全员共用</span>
              <span className="hint">{active.model_name} · {active.api_base || '未填端点'}</span></>
          : <span className="badge err">未配置模型</span>}
        <span className="hint" style={{ marginLeft: 'auto' }}>共享配置由客服/管理员维护，客服与终端用户提问共用</span>
        <button className="btn primary sm" onClick={() => startEdit(null)}>＋ 新增模型</button>
      </div>
      {err && <div style={{ color: 'var(--err)', margin: '8px 0' }}>{err}</div>}

      {form && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>{form.id ? `编辑模型 #${form.id}` : '新增模型'}</h3>
          <div className="grid2">
            <div className="field">
              <label>配置名称（用于列表/切换显示）<span className="hint" style={{ color: 'var(--err)' }}> *</span></label>
              <input className="input" value={form.name} onChange={set('name')} placeholder="如：GPT-4o 生产 / DeepSeek 测试" />
            </div>
            <div className="field">
              <label>模型名称</label>
              <input className="input" value={form.model_name} onChange={set('model_name')}
                placeholder="如：deepseek-chat / gpt-3.5-turbo / qwen-turbo" />
            </div>
            <div className="field">
              <label>API Base（OpenAI 兼容）</label>
              <input className="input" value={form.api_base} onChange={set('api_base')}
                placeholder="https://api.deepseek.com/v1  /  https://api.openai.com/v1" />
              {form.api_base && (() => {
                const m = PROVIDERS.find((p) => form.api_base.includes(p.key))
                return m ? <div className="hint">已识别为 <b>{m.note}</b>，已自动预填模型名「{m.model}」</div>
                  : <div className="hint">未识别的端点，请确保路径以 /v1 结尾，并填入正确的模型名</div>
              })()}
            </div>
            <div className="field">
              <label>API Key
                {form.id && form.configured && <span className="hint"> · 已设置（留空保留；点 ✕ 清空）</span>}
                {form._clearKey && <span className="hint" style={{ color: 'var(--err)' }}> · 本次将清空 Key</span>}
              </label>
              <div style={{ display: 'flex', gap: 6 }}>
                <input className="input" type={form._showKey ? 'text' : 'password'}
                  value={form.api_key} onChange={set('api_key')}
                  placeholder={form.id && form.configured
                    ? '留空=保留当前 Key；输入新值=替换' : 'sk-...（必填）'}
                  disabled={form._clearKey}
                  style={{ flex: 1 }} />
                {form.api_key && (
                  <button className="btn sm" onClick={() => setForm({ ...form, _showKey: !form._showKey })}>
                    {form._showKey ? '隐藏' : '显示'}
                  </button>
                )}
                {form.id && form.configured && !form._clearKey && (
                  <button className="btn sm danger" onClick={() => setForm({ ...form, _clearKey: true, api_key: '', _showKey: false })}
                    title="清空已保存的 API Key">✕ 清空</button>
                )}
                {form._clearKey && (
                  <button className="btn sm" onClick={() => setForm({ ...form, _clearKey: false })}>取消清空</button>
                )}
              </div>
            </div>
          </div>
          <div className="field" style={{ width: '48%' }}><label>Temperature（0~1）</label>
            <input className="input" type="number" step="0.1" min="0" max="1" value={form.temperature} onChange={set('temperature')} /></div>
          <div className="row" style={{ marginTop: 8 }}>
            <button className="btn primary" onClick={save}>保存</button>
            <button className="btn" onClick={testFromForm}>保存并测试连接</button>
            <button className="btn" onClick={() => { setForm(null); setErr('') }}>取消</button>
          </div>
          {form.id && <TestResult t={testR[form.id]} />}
        </div>
      )}

      {items.map((it) => (
        <div className="card" key={it.id} onClick={() => startEdit(it)}>
          <div className="row" style={{ justifyContent: 'space-between' }}>
            <b>{it.name}
              {it.is_active && <span className="badge ok" style={{ marginLeft: 8 }}>激活中</span>}
              <span className="badge" style={{ marginLeft: 8 }}>全员共用</span>
            </b>
            <span className="row" onClick={(e) => e.stopPropagation()}>
              <button className="btn sm" onClick={() => test(it)}>
                {testR[it.id] === 'ing' ? '测试中…' : '测试连接'}</button>
              {!it.is_active && <button className="btn sm primary" onClick={() => activate(it.id)}>设为激活</button>}
              <button className="btn sm danger" onClick={() => remove(it)}>删除</button>
            </span>
          </div>
          <div className="hint" style={{ marginTop: 6 }}>
            模型 <b>{it.model_name || '—'}</b> · 端点 {it.api_base || '—'} · Key {it.configured ? it.api_key : '未配置'}
            {it.temperature != null && <> · temperature {it.temperature}</>}
          </div>
          <TestResult t={testR[it.id]} />
          <div className="hint" style={{ marginTop: 6 }}>点击卡片可继续修改该配置</div>
        </div>
      ))}
      {!items.length && <div className="card empty">
        还没有共享模型配置。由客服/管理员新增并激活模型后，客服与终端用户提问都会使用该模型；未配置时仅返回知识库引用回显。点击右上「＋ 新增模型」开始
      </div>}
    </div>
  )
}

/* ================= 分块与检索参数（保持单行 upsert） ================= */
function RetrievalForm() {
  const [f, setF] = useState(null)
  const load = async () => { setF(await api.get('/config/retrieval')) }
  useEffect(() => { load().catch(() => {}) }, [])
  const num = (k) => (e) => setF({ ...f, [k]: Number(e.target.value) })
  const boo = (k) => (e) => setF({ ...f, [k]: e.target.checked })
  const save = async () => { try { await api.put('/config/retrieval', f); alert('已保存（检索参数即时生效；分块参数下次建库生效）') } catch (e) { alert(e.message) } }
  if (!f) return null
  const numField = (label, k, hint) => (
    <div className="field"><label>{label}</label>
      <input className="input" type="number" value={f[k]} onChange={num(k)} />
      {hint && <div className="hint">{hint}</div>}
    </div>)
  return (
    <div className="grid2">
      <div className="card">
        <h3 style={{ marginTop: 0 }}>分块参数<span className="badge warn" style={{ marginLeft: 8 }}>下次建库生效</span></h3>
        {numField('子块大小 chunk_size', 'chunk_size', '检索最小单元，默认 512 字符')}
        {numField('子块重叠 chunk_overlap', 'chunk_overlap')}
        {numField('父块大小 parent_chunk_size', 'parent_chunk_size', '作为 LLM 上下文回带，默认 1536')}
      </div>
      <div className="card">
        <h3 style={{ marginTop: 0 }}>检索参数<span className="badge ok" style={{ marginLeft: 8 }}>即时生效</span></h3>
        <div className="row">
          <div style={{ width: '48%' }}>{numField('Top-K 返回条数', 'top_k')}</div>
          <div style={{ width: '48%' }}>{numField('相似度阈值（拒答）', 'similarity_threshold')}</div>
        </div>
        <label className="check"><input type="checkbox" checked={f.enable_hybrid} onChange={boo('enable_hybrid')} /> 启用混合检索（向量 + BM25 词法）</label>
        <label className="check" style={{ marginTop: 8 }}><input type="checkbox" checked={f.enable_rerank} onChange={boo('enable_rerank')} /> 启用 BGE reranker 精排</label>
        <div style={{ marginTop: 14 }}>{numField('rerank Top-K', 'rerank_top_k')}</div>
        <button className="btn primary" onClick={save}>保存</button>
      </div>
    </div>
  )
}

/* ================= 敏感词库（企业自定义词表；基线词库为只读文件） ================= */
function SensitiveWords() {
  const isAdmin = auth.role === 'admin'
  const [items, setItems] = useState([])
  const [stats, setStats] = useState({})
  const [form, setForm] = useState(null)
  const [err, setErr] = useState('')

  const load = async () => {
    const r = await api.get('/config/sensitive')
    setItems(r.items || [])
    setStats(r.stats || {})
  }
  useEffect(() => { load().catch((e) => setErr(e.message)) }, [])

  const startAdd = () => setForm({ id: null, word: '', allow_short: false, note: '' })
  const startEdit = (it) => setForm({ id: it.id, word: it.word, allow_short: it.allow_short, note: it.note || '' })

  const save = async () => {
    setErr('')
    const w = (form.word || '').trim()
    if (!w) { setErr('请填写敏感词'); return }
    const body = { word: w, allow_short: !!form.allow_short, note: form.note || '' }
    try {
      if (form.id) await api.put(`/config/sensitive/${form.id}`, body)
      else await api.post('/config/sensitive', body)
      setForm(null); load()
    } catch (e) { setErr(e.message) }
  }

  const toggle = async (it) => {
    try { await api.put(`/config/sensitive/${it.id}`, { enabled: !it.enabled }); load() } catch (e) { alert(e.message) }
  }
  const toggleShort = async (it) => {
    try { await api.put(`/config/sensitive/${it.id}`, { allow_short: !it.allow_short }); load() } catch (e) { alert(e.message) }
  }
  const remove = async (it) => {
    if (!confirm(`删除敏感词「${it.word}」？`)) return
    try { await api.delete(`/config/sensitive/${it.id}`); load() } catch (e) { alert(e.message) }
  }

  return (
    <div>
      <div className="card" style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '12px 18px' }}>
        <span className="badge ok">生效 {stats.word_count ?? 0} 词</span>
        <span className="hint">短词（≤{stats.short_word_len ?? 2}字）默认受守卫不生效，需显式开启豁免</span>
        {isAdmin
          ? <button className="btn primary sm" style={{ marginLeft: 'auto' }} onClick={startAdd}>＋ 新增敏感词</button>
          : <span className="hint" style={{ marginLeft: 'auto' }}>客服只读</span>}
      </div>
      {err && <div style={{ color: 'var(--err)', margin: '8px 0' }}>{err}</div>}

      {form && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>{form.id ? `编辑敏感词 #${form.id}` : '新增敏感词'}</h3>
          <div className="grid2">
            <div className="field">
              <label>敏感词<span className="hint" style={{ color: 'var(--err)' }}> *</span></label>
              <input className="input" value={form.word} disabled={!!form.id}
                onChange={(e) => setForm({ ...form, word: e.target.value })} placeholder="命中即拦截/脱敏" />
              {form.id && <div className="hint">词内容不可修改，如需变更请删除后重新添加</div>}
            </div>
            <div className="field">
              <label>备注</label>
              <input className="input" value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} placeholder="如：政治 / 竞品 / 脏话" />
            </div>
          </div>
          <label className="check" style={{ marginTop: 8 }}>
            <input type="checkbox" checked={form.allow_short} onChange={(e) => setForm({ ...form, allow_short: e.target.checked })} />
            短词豁免（词长度 ≤ {stats.short_word_len ?? 2} 时默认不生效，勾选后强制生效）
          </label>
          <div className="row" style={{ marginTop: 8 }}>
            <button className="btn primary" onClick={save}>保存</button>
            <button className="btn" onClick={() => setForm(null)}>取消</button>
          </div>
        </div>
      )}

      {items.map((it) => (
        <div className="card" key={it.id} onClick={isAdmin ? () => startEdit(it) : undefined}
          style={isAdmin ? { cursor: 'pointer' } : {}}>
          <div className="row" style={{ justifyContent: 'space-between' }}>
            <b>{it.word}</b>
            <span className="row" onClick={(e) => e.stopPropagation()}>
              {isAdmin && (
                <>
                  <label className="check" style={{ marginRight: 10 }}>
                    <input type="checkbox" checked={it.enabled} onChange={() => toggle(it)} /> 启用
                  </label>
                  <label className="check" style={{ marginRight: 10 }}>
                    <input type="checkbox" checked={it.allow_short} onChange={() => toggleShort(it)} /> 短词豁免
                  </label>
                  <button className="btn sm danger" onClick={() => remove(it)}>删除</button>
                </>
              )}
              {!it.enabled && <span className="badge" style={{ marginRight: 8 }}>已停用</span>}
              {it.allow_short && <span className="badge warn">短词豁免</span>}
            </span>
          </div>
          <div className="hint" style={{ marginTop: 6 }}>
            备注：{it.note || '—'} · 添加人 {it.created_by || '—'} · {it.created_at}
          </div>
          {isAdmin && <div className="hint" style={{ marginTop: 6 }}>点击卡片可编辑备注 / 豁免</div>}
        </div>
      ))}
      {!items.length && !form && (
        <div className="card empty">
          还没有自定义敏感词。命中的提问会被拦截、回答中的敏感词会被脱敏（逐字替换为 *）。点击右上「＋ 新增敏感词」开始
        </div>
      )}
    </div>
  )
}
