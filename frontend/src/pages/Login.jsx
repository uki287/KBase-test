import React, { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, auth } from '../api.js'

export default function Login() {
  const nav = useNavigate()
  /* 不再预填 admin/admin123：预填等于把默认口令摆在页面上，一点即入管理员 */
  const [u, setU] = useState('')
  const [p, setP] = useState('')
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
        <div className="field"><label htmlFor="login-u">账号</label>
          <input id="login-u" className="input" value={u} autoComplete="username"
            onChange={(e) => setU(e.target.value)} autoFocus /></div>
        <div className="field"><label htmlFor="login-p">密码</label>
          <input id="login-p" className="input" type="password" value={p} autoComplete="current-password"
            onChange={(e) => setP(e.target.value)} /></div>
        {err && <div style={{ color: 'var(--err)', marginBottom: 10 }}>{err}</div>}
        <button className="btn primary" style={{ width: '100%' }} disabled={busy}>
          {busy ? '登录中…' : '登 录'}
        </button>
        <div className="hint" style={{ marginTop: 12 }}>
          账号由管理员分配。首次部署请用 backend/.env 中配置的管理员账号登录，并立即修改密码。
        </div>
      </form>
    </div>
  )
}
