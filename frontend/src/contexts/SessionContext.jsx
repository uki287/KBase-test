// SessionContext —— 把会话历史从 Chat 提升到 App 级别（侧栏复用）
import React, { createContext, useContext, useEffect, useState } from 'react'
import { api } from '../api.js'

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
      } catch { /* 401 时会跳登录 */ }
    })()
  }, [])

  const openSess = (s) => setSid(s)
  const newSess = async () => {
    const d = await api.post('/chat/sessions', { title: '新对话' })
    setSessions(await api.get('/chat/sessions'))
    setSid(d.session_id)
  }
  const delSess = async (s) => {
    if (!confirm('删除该会话及其消息？')) return
    await api.delete(`/chat/sessions/${s}`)
    const list = await api.get('/chat/sessions')
    setSessions(list)
    if (s === sid) setSid(list[0]?.session_id || '')
  }
  const refresh = async () => { setSessions(await api.get('/chat/sessions')) }

  return (
    <SessionCtx.Provider value={{ sessions, sid, openSess, newSess, delSess, refresh }}>
      {children}
    </SessionCtx.Provider>
  )
}
