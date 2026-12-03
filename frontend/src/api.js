// api.js —— axios 封装（统一响应 {code,message,data} 解包）+ SSE 流式客户端（带超时）
import axios from 'axios'

const TOKEN_KEY = 'kb_token'
const USER_KEY = 'kb_user'

/* 登出/换账号时需要一并失效的模块级缓存（由各模块注册清理函数）。
   典型场景：AnswerBlock 的转人工配置按账号+企业缓存，不清就会把上一账号的
   拒答文案/客服热线带给下一个登录的人。 */
const _clearHooks = new Set()
export function onAuthClear(fn) {
  _clearHooks.add(fn)
  return () => _clearHooks.delete(fn)
}

export const auth = {
  get token() { return localStorage.getItem(TOKEN_KEY) || '' },
  get user() { try { return JSON.parse(localStorage.getItem(USER_KEY)) } catch { return null } },
  get role() { return this.user?.role || 'customer' },
  set({ token, user }) { localStorage.setItem(TOKEN_KEY, token); localStorage.setItem(USER_KEY, JSON.stringify(user)) },
  clear() {
    localStorage.removeItem(TOKEN_KEY)
    localStorage.removeItem(USER_KEY)
    _clearHooks.forEach((fn) => { try { fn() } catch { /* 单个清理失败不影响登出 */ } })
  },
}

export const api = axios.create({ baseURL: '/api', timeout: 60000 })

api.interceptors.request.use((cfg) => {
  if (auth.token) cfg.headers.Authorization = `Bearer ${auth.token}`
  return cfg
})

// 统一响应体 {code,message,data} 解包。两条路径（HTTP 2xx / 非 2xx）共用，
// 因为后端方案 A 会把业务错误映射到对应 HTTP 状态码（401/403/404…），
// 若只在成功分支处理，登录态失效将不再触发自动跳登录。
function unwrapEnvelope(b) {
  if (b && typeof b === 'object' && 'code' in b) {
    if (b.code === 0) return b.data
    const err = new Error(b.message || '请求失败')
    err.code = b.code
    if (b.code === 1001) { auth.clear(); if (!location.hash.includes('/login')) location.hash = '#/login' }
    return Promise.reject(err)
  }
  return b
}

api.interceptors.response.use(
  (resp) => unwrapEnvelope(resp.data),
  (err) => {
    const b = err.response?.data
    if (b && typeof b === 'object' && 'code' in b) return unwrapEnvelope(b)
    const code = err.response?.status
    const e = new Error(err.response?.statusText || err.message || '网络错误')
    if (code) e.code = code
    return Promise.reject(e)
  },
)

export const fmtSize = (n) => (n == null ? '—' : n > 1048576 ? `${(n / 1048576).toFixed(1)}MB` : n > 1024 ? `${(n / 1024).toFixed(0)}KB` : `${n}B`)

// 流式对话：fetch POST 读 SSE 帧（event/data），逐帧回调
// 两层超时：整体 timeout（默认 90s） + 静默 idleTimeout（默认 30s 无任何帧即中止），避免界面无限转圈
// externalSignal：调用方可传自己的 AbortController.signal 主动取消（切会话/卸载时用），
// 主动取消不报错（不会走 onError），与超时中止区分开。
export async function chatStream(sessionId, content, handlers, timeout = 90000,
                                 idleTimeout = 30000, externalSignal = null) {
  const { onStage, onCitations, onDelta, onDone, onError } = handlers
  const ac = new AbortController()
  let canceled = false
  const onExternalAbort = () => { canceled = true; ac.abort() }
  if (externalSignal) {
    if (externalSignal.aborted) { canceled = true; ac.abort() }
    else externalSignal.addEventListener('abort', onExternalAbort, { once: true })
  }
  let idleTimer = null
  let idleFired = false
  const armIdle = () => {
    clearTimeout(idleTimer)
    idleTimer = setTimeout(() => { idleFired = true; ac.abort() }, idleTimeout)
  }
  const timer = setTimeout(() => ac.abort(), timeout)
  armIdle()
  try {
    const resp = await fetch(`/api/chat/sessions/${sessionId}/messages`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${auth.token}` },
      body: JSON.stringify({ content }),
      signal: ac.signal,
    })
    // 非 2xx：后端以统一信封返回业务错误（如会话不存在 404 / 权限不足 403），
    // 解析出来交给 onError，避免只抛出无意义的 "HTTP 404" 或界面无反馈。
    if (!resp.ok || !resp.body) {
      let code = resp.status, message = `请求失败（HTTP ${resp.status}）`
      try {
        const b = await resp.json()
        if (b && typeof b === 'object' && 'code' in b) { code = b.code; message = b.message || message }
      } catch { /* 非 JSON 响应，保留默认文案 */ }
      if (code === 1001) { auth.clear(); if (!location.hash.includes('/login')) location.hash = '#/login' }
      if (!canceled) onError?.({ code, message })
      return
    }
    const reader = resp.body.getReader()
    const dec = new TextDecoder()
    let buffer = ''
    const dispatch = (frame) => {
      let event = ''
      const data = []
      for (const line of frame.split('\n')) {
        const t = line.trim()
        if (t.startsWith('event:')) event = t.slice(6).trim()
        else if (t.startsWith('data:')) data.push(t.slice(5).trim())
      }
      if (!data.length) return
      let obj
      try { obj = JSON.parse(data.join('\n')) } catch { return }
      if (event === 'stage') onStage?.(obj)
      else if (event === 'citations') onCitations?.(obj.citations || [])
      else if (event === 'delta') onDelta?.(obj.text || '')
      else if (event === 'done') onDone?.(obj)
      else if (event === 'error') onError?.(obj)
    }
    const pump = () => {
      let idx
      while ((idx = buffer.indexOf('\n\n')) >= 0) {
        const frame = buffer.slice(0, idx)
        buffer = buffer.slice(idx + 2)
        if (frame.trim()) dispatch(frame)
      }
    }
    try {
      for (;;) {
        const { done, value } = await reader.read()
        if (done) break
        armIdle()                                   // 收到数据即重置静默计时
        buffer += dec.decode(value, { stream: true })
        pump()
      }
      buffer += dec.decode()
      pump()
      if (buffer.trim()) dispatch(buffer)
    } catch (e) {
      if (e.name === 'AbortError') {
        if (canceled) return                         // 调用方主动取消：静默退出
        onError?.(idleFired
          ? { code: -2, message: `长时间无响应（${Math.round(idleTimeout / 1000)} 秒），已中止，请重试` }
          : { code: -1, message: '响应超时，请重试' })
        return
      }
      throw e
    }
  } finally {
    clearTimeout(timer)
    clearTimeout(idleTimer)
    externalSignal?.removeEventListener?.('abort', onExternalAbort)
  }
}
