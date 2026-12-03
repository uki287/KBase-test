import React, { useEffect, useRef, useState } from 'react'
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
  // 知识库（文档/知识块）与配置中心按 PRD §2.2 权限矩阵，仅管理员可见
  { to: '/kb',   ic: '📚', label: '知识库',   roles: ['admin'] },
  { to: '/config', ic: '⚙️', label: '配置中心', roles: ['admin'] },
  { to: '/admin',  ic: '📊', label: '管理后台', roles: ['admin', 'cs'] },
]

/* 对话页左栏宽度：默认 240px，可拖拉；下限 180px（保证会话项两行标题可读），
   上限为【页面宽度的 1/5】——避免会话栏把正文挤窄（V6.18）。
   宽度记入 localStorage，下次进入沿用。 */
const ASIDE_DEFAULT = 240
const ASIDE_MIN = 180
const ASIDE_W_KEY = 'kb_aside_w'

const asideMaxW = () => {
  const vw = window.innerWidth || document.documentElement.clientWidth || 1280
  return Math.max(ASIDE_MIN, Math.round(vw / 5))
}
const clampAsideW = (w) => Math.min(asideMaxW(), Math.max(ASIDE_MIN, Math.round(w || ASIDE_DEFAULT)))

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
  /* V6.18 左栏宽度（拖拉调整） */
  const [asideW, setAsideW] = useState(() => clampAsideW(Number(localStorage.getItem(ASIDE_W_KEY))))
  const [dragging, setDragging] = useState(false)
  const drag = useRef(null)
  const toggleAside = () => {
    drag.current = null                  // 收起时若正在拖动，清掉残留状态（否则 body 会留在拖动态）
    setDragging(false)
    setAsideOpen((v) => {
      localStorage.setItem('kb_aside', v ? '0' : '1')
      return !v
    })
  }

  // 视口变化 → 重新夹取（"页面 1/5"这一上限随窗口宽度变化）
  useEffect(() => {
    const onResize = () => setAsideW((w) => clampAsideW(w))
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])
  useEffect(() => { localStorage.setItem(ASIDE_W_KEY, String(asideW)) }, [asideW])
  // 拖动期间整页保持 col-resize 且禁止选中文字，避免拖过正文时蓝屏选词
  useEffect(() => {
    document.body.classList.toggle('aside-resizing', dragging)
    return () => document.body.classList.remove('aside-resizing')
  }, [dragging])

  const beginDrag = (e) => {
    if (e.button !== 0) return
    e.preventDefault()
    drag.current = { x: e.clientX, base: asideW }
    setDragging(true)
    // 指针捕获：拖出拖拉条范围也持续收到 move（合成事件无活动指针，需容错）
    try { e.currentTarget.setPointerCapture?.(e.pointerId) } catch { /* ignore */ }
  }
  const moveDrag = (e) => {
    const d = drag.current
    if (!d) return
    d.x2 = e.clientX
    if (d.raf) return                       // 每帧最多更新一次：跟手且不产生多余渲染
    d.raf = requestAnimationFrame(() => {
      d.raf = 0
      setAsideW(clampAsideW(d.base + (d.x2 - d.x)))
    })
  }
  const endDrag = (e) => {
    const d = drag.current
    if (!d) return
    if (d.raf) cancelAnimationFrame(d.raf)
    drag.current = null
    setDragging(false)
    try { e.currentTarget.releasePointerCapture?.(e.pointerId) } catch { /* 已释放则忽略 */ }
  }
  const onSplitterKey = (e) => {
    const step = e.shiftKey ? 40 : 12
    if (e.key === 'ArrowLeft') { e.preventDefault(); setAsideW((w) => clampAsideW(w - step)) }
    else if (e.key === 'ArrowRight') { e.preventDefault(); setAsideW((w) => clampAsideW(w + step)) }
    else if (e.key === 'Home') { e.preventDefault(); setAsideW(clampAsideW(ASIDE_DEFAULT)) }
  }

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
            <>
              <aside className="app-aside" style={{ width: asideW }}>
                <SessionList onCollapse={toggleAside} />
              </aside>
              {/* 拖拉条：左右各压 4px 热区（负外边距不占布局宽度 → 拖动时正文不抖） */}
              <div
                className={'aside-splitter' + (dragging ? ' dragging' : '')}
                role="separator" aria-orientation="vertical" tabIndex={0}
                aria-label="拖动调整会话栏宽度" aria-valuenow={asideW}
                aria-valuemin={ASIDE_MIN} aria-valuemax={asideMaxW()}
                title={`按住拖动调整宽度（最大为页面的 1/5 = ${asideMaxW()}px，双击恢复 ${ASIDE_DEFAULT}px）`}
                onPointerDown={beginDrag} onPointerMove={moveDrag}
                onPointerUp={endDrag} onPointerCancel={endDrag}
                onLostPointerCapture={endDrag}
                onDoubleClick={() => setAsideW(clampAsideW(ASIDE_DEFAULT))}
                onKeyDown={onSplitterKey}
              >
                {dragging && <span className="split-tip">{asideW}px ／ 上限 {asideMaxW()}px</span>}
              </div>
            </>
          )}
          {/* 收起后的常驻入口：左边缘的「会话」抽屉标签（V6.18）
              此前收起后只剩标题旁一个极小的 ☰，用户找不到恢复入口 */}
          {onChat && !asideOpen && (
            <button type="button" className="aside-tab" onClick={toggleAside}
              title="展开会话栏（查看历史会话）" aria-label="展开会话栏">
              <span className="aside-tab-ic" aria-hidden="true">☰</span>
              <span className="aside-tab-tx">会话</span>
            </button>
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
        <Route path="/kb" element={<RoleGuard roles={['admin']}><Kb /></RoleGuard>} />
        <Route path="/config" element={<RoleGuard roles={['admin']}><Config /></RoleGuard>} />
        <Route path="/admin" element={<RoleGuard roles={['admin', 'cs']}><Admin /></RoleGuard>} />
      </Route>
      <Route path="*" element={<Navigate to="/chat" replace />} />
    </Routes>
  )
}
