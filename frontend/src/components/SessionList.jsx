// SessionList —— 对话页左侧栏的会话列表（V6.17）
// 每项 = 标题 + 最后一条提问摘要 + 时间，并按 今天 / 昨天 / 更早 分组
// （此前只有标题，而标题默认是「新对话」，导致列表完全无法辨认）
import React from 'react'
import { useSession } from '../contexts/SessionContext.jsx'

/* 库里存的是 UTC 字符串（"YYYY-MM-DD HH:MM:SS"），显示前转本地时间 */
const parseUTC = (s) => {
  if (!s) return null
  const d = new Date(String(s).replace(' ', 'T') + 'Z')
  return Number.isNaN(d.getTime()) ? null : d
}
const dayKey = (d) => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`
const pad = (n) => String(n).padStart(2, '0')

const fmtTime = (s) => {
  const d = parseUTC(s)
  if (!d) return ''
  const now = new Date()
  if (dayKey(d) === dayKey(now)) return `${pad(d.getHours())}:${pad(d.getMinutes())}`
  if (dayKey(d) === dayKey(new Date(now.getTime() - 86400000))) return '昨天'
  const md = `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
  return d.getFullYear() === now.getFullYear() ? md : `${d.getFullYear()}-${md}`
}

const GROUP_ORDER = ['今天', '昨天', '更早']
const groupOf = (s) => {
  const d = parseUTC(s)
  if (!d) return '更早'
  const now = new Date()
  if (dayKey(d) === dayKey(now)) return '今天'
  if (dayKey(d) === dayKey(new Date(now.getTime() - 86400000))) return '昨天'
  return '更早'
}

export default function SessionList({ onCollapse }) {
  const { sessions, sid, openSess, newSess, delSess } = useSession()
  const groups = GROUP_ORDER
    .map((name) => ({ name, items: sessions.filter((s) => groupOf(s.last_at || s.created_at) === name) }))
    .filter((g) => g.items.length)

  return (
    <div className="sess-list-col">
      <div className="sess-head">
        <b>会话</b>
        {onCollapse && (
          <button type="button" className="icon-btn" onClick={onCollapse}
            title="收起会话栏（点顶栏 ☰ 可再展开）" aria-label="收起会话栏">«</button>
        )}
      </div>

      <button type="button" className="btn primary new-sess" onClick={newSess}>＋ 新建对话</button>

      <div className="sess-list">
        {groups.map((g) => (
          <div key={g.name} className="sess-group">
            <div className="sess-group-h">{g.name}</div>
            {g.items.map((s) => (
              /* 键盘可达：role=button + tabIndex + Enter/Space（此前只有 div onClick，键盘用户无法选中会话） */
              <div key={s.session_id}
                className={'sess-item' + (s.session_id === sid ? ' on' : '')}
                role="button" tabIndex={0}
                aria-current={s.session_id === sid ? 'true' : undefined}
                onClick={() => openSess(s.session_id)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openSess(s.session_id) }
                }}
                title={s.last_message || s.title || '新对话'}>
                <div className="sess-line1">
                  <span className="s-title">{s.title || '新对话'}</span>
                  <span className="s-time">{fmtTime(s.last_at || s.created_at)}</span>
                </div>
                <div className="sess-line2">
                  <span className="s-prev">{s.last_message || '（暂无提问）'}</span>
                  <span className="x" role="button" tabIndex={0}
                    aria-label={`删除会话「${s.title || '新对话'}」`} title="删除该会话"
                    onClick={(e) => { e.stopPropagation(); delSess(s.session_id) }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault(); e.stopPropagation(); delSess(s.session_id)
                      }
                    }}>✕</span>
                </div>
              </div>
            ))}
          </div>
        ))}
        {!sessions.length && <div className="hint" style={{ padding: 8 }}>还没有会话，点上面「新建对话」开始</div>}
      </div>
    </div>
  )
}
