import React, { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, auth } from '../api.js'

export default function Login() {
  const nav = useNavigate()
  const [u, setU] = useState('admin')
  const [p, setP] = useState('admin123')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async (e) => {
    e.preventDefault()
    setBusy(true); setErr('')
    try {
      const data = await api.post('/auth/login', { username: u, password: p })
      auth.set(data)
      nav('/chat')
    } catch (e2) { setErr(e2.message) } finally { setBusy(false) }
  }

  return (
    <div style={{ height: '100vh', display: 'grid', placeItems: 'center' }}>
      <form className="card" style={{ width: 360, padding: 28 }} onSubmit={submit}>
        <div className="brand" style={{ padding: 0, marginBottom: 18 }}>
          <span className="dot">知</span>
          <span>企业知识库智能客服</span>
        </div>
        <div className="field"><label>账号</label>
          <input className="input" value={u} onChange={(e) => setU(e.target.value)} autoFocus /></div>
        <div className="field"><label>密码</label>
          <input className="input" type="password" value={p} onChange={(e) => setP(e.target.value)} /></div>
        {err && <div style={{ color: 'var(--err)', marginBottom: 10 }}>{err}</div>}
        <button className="btn primary" style={{ width: '100%' }} disabled={busy}>
          {busy ? '登录中…' : '登 录'}
        </button>
        <div className="hint" style={{ marginTop: 12 }}>默认管理员：admin / admin123（可在用户管理修改）</div>
      </form>
    </div>
  )
}
