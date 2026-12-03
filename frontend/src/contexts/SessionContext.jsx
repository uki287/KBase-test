// SessionContext —— 把会话历史从 Chat 提升到 App 级别（侧栏复用）
import React, { createContext, useContext, useEffect, useState } from 'react'
import { api } from '../api.js'
import { toastError } from '../toast.js'

const SessionCtx = createContext(null)
export const useSession = () => useContext(SessionCtx)

export function SessionProvider({ children }) {
  const [sessions, setSessions] = useState([])
  const [sid, setSid] = useState('')
  // 初始化：拉列表 + 自动选/建第一条
  useEffect(() => {
    (async () => {
      try {
        const list = await api.get('/chat/sessions')
        if (list.length) { setSessions(list); setSid(list[0].session_id) }
        else {
          const d = await api.post('/chat/sessions', { title: '新对话' })
          setSessions([d]); setSid(d.session_id)
        }
      } catch { /* 401 时会跳登录（拦截器已处理），其余失败保持空列表不打扰用户 */ }
    })()
  }, [])

  const openSess = (s) => setSid(s)
  /* 新建/删除/刷新都可能失败（网络、权限、会话已删）。
     此前这些 await 没有 try/catch → 失败变成 unhandled rejection，界面毫无反馈。 */
  const newSess = async () => {
    try {
      const d = await api.post('/chat/sessions', { title: '新对话' })
      setSessions(await api.get('/chat/sessions'))
      setSid(d.session_id)
      return d
    } catch (e) {
      toastError(e)
      return null
    }
  }
  const delSess = async (s) => {
    if (!confirm('删除该会话及其消息？')) return
    try {
      await api.delete(`/chat/sessions/${s}`)
      const list = await api.get('/chat/sessions')
      setSessions(list)
      if (s === sid) setSid(list[0]?.session_id || '')
    } catch (e) {
      toastError(e)
    }
  }
  const refresh = async () => {
    try { setSessions(await api.get('/chat/sessions')) } catch { /* 静默：列表刷新失败不打断对话 */ }
  }

  return (
    <SessionCtx.Provider value={{ sessions, sid, openSess, newSess, delSess, refresh }}>
      {children}
    </SessionCtx.Provider>
  )
}
