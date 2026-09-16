import React, { useState } from 'react'
import { Navigate, NavLink, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import { auth } from './api.js'
import Login from './pages/Login.jsx'
import Chat from './pages/Chat.jsx'
import Kb from './pages/Kb.jsx'
import Config from './pages/Config.jsx'
import Admin from './pages/Admin.jsx'
import SessionList from './components/SessionList.jsx'
import { SessionProvider } from './contexts/SessionContext.jsx'

const MENU = [
  { to: '/chat', ic: '💬', label: '智能问答', roles: ['admin', 'cs', 'customer'] },
  { to: '/kb',   ic: '📚', label: '知识库',   roles: ['admin', 'cs'] },
  { to: '/config', ic: '⚙️', label: '配置中心', roles: ['admin', 'cs'] },
  { to: '/admin',  ic: '📊', label: '管理后台', roles: ['admin', 'cs'] },
]

function Shell() {
  const u = auth.user
  const loc = useLocation()
  const allowed = MENU.filter((m) => m.roles.includes(u?.role))
  const onChat = loc.pathname.startsWith('/chat')
  /* V6.17 对话页左栏：宽屏默认展开、窄屏默认收起；用户的手动选择记入 localStorage */
  const [asideOpen, setAsideOpen] = useState(() => {
    const saved = localStorage.getItem('kb_aside')
    if (saved === '1') return true
    if (saved === '0') return false
    return window.innerWidth >= 1280
  })
  const toggleAside = () => setAsideOpen((v) => {
    localStorage.setItem('kb_aside', v ? '0' : '1')
    return !v
  })
  const logout = () => { auth.clear(); location.hash = '#/login' }
  return (
    <SessionProvider>
      <div className="app-frame">
        <header className="topbar">
          <div className="brand">
            <span className="dot">知</span> 企业知识库<span style={{ color: 'var(--brand)' }}>AI</span>
          </div>
          <nav className="topmenu">
            {allowed.map((m) => (
              <NavLink key={m.to} to={m.to} end={m.to === '/chat'}>
                <span className="ic">{m.ic}</span>{m.label}
              </NavLink>
            ))}
          </nav>
          <div className="who">
            {u && <span>{u.username}（{u.role}）</span>}
            <button className="btn sm" onClick={logout}>退出</button>
          </div>
        </header>
        <div className="app-body">
          {/* 对话页左栏（会话列表）；其它页不渲染。折叠状态由顶栏「☰」控制 */}
          {onChat && asideOpen && (
            <aside className="app-aside"><SessionList onCollapse={toggleAside} /></aside>
          )}
          <main className={'app-main' + (onChat ? ' spotlight-main' : '') + (onChat && asideOpen ? ' aside-open' : '')}>
            <Outlet context={{ asideOpen, toggleAside }} />
          </main>
        </div>
      </div>
    </SessionProvider>
  )
}

function RoleGuard({ roles, children }) {
  const u = auth.user
  if (!u || !roles.includes(u.role)) return <Navigate to="/chat" replace />
  return children
}

function RequireAuth() {
  const loc = useLocation()
  return auth.token ? <Shell /> : <Navigate to="/login" replace state={{ from: loc.pathname }} />
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route element={<RequireAuth />}>
        <Route path="/chat" element={<RoleGuard roles={MENU[0].roles}><Chat /></RoleGuard>} />
        <Route path="/kb" element={<RoleGuard roles={['admin', 'cs']}><Kb /></RoleGuard>} />
        <Route path="/config" element={<RoleGuard roles={['admin', 'cs']}><Config /></RoleGuard>} />
        <Route path="/admin" element={<RoleGuard roles={['admin', 'cs']}><Admin /></RoleGuard>} />
      </Route>
      <Route path="*" element={<Navigate to="/chat" replace />} />
    </Routes>
  )
}
