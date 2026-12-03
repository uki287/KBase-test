// toast.js —— 轻量全局提示（无依赖、无组件库）
//
// 背景：此前各页面的错误反馈有四种风格并存（alert / 页内 flash / 内联 setErr / 静默 catch），
// 同一个"保存失败"在不同页面表现完全不同，用户无法预期。这里收敛成一个入口：
//   import { toast } from '../toast.js'
//   catch (e) { toast(e.message, 'error') }
//
// alert 的替换理由：alert 会阻塞渲染线程（流式问答期间会卡住动画）、无法自动消失、
// 样式不可控，且在移动端弹窗体验差。

const MAX_TOASTS = 4
const DURATION = 2600

let host = null
let seq = 0

function ensureHost() {
  if (host && document.body.contains(host)) return host
  host = document.createElement('div')
  host.className = 'toast-host'
  host.setAttribute('role', 'status')
  host.setAttribute('aria-live', 'polite')
  document.body.appendChild(host)
  return host
}

/**
 * 显示一条提示。
 * @param {string} message 文案
 * @param {'info'|'ok'|'error'|'warn'} type 类型（决定配色）
 * @param {number} duration 毫秒，0 表示不自动关闭
 */
export function toast(message, type = 'info', duration = DURATION) {
  const text = String(message ?? '').trim()
  if (!text) return () => {}
  const root = ensureHost()
  // 超出上限先移除最旧的，避免错误连发时刷屏
  while (root.children.length >= MAX_TOASTS) root.removeChild(root.firstChild)

  const el = document.createElement('div')
  el.className = `toast toast-${type}`
  el.dataset.id = String(++seq)
  el.textContent = text
  root.appendChild(el)
  // 下一帧再加 in 类，保证过渡生效（同步添加会被合并成一次样式计算而看不到动画）
  requestAnimationFrame(() => el.classList.add('in'))

  let timer = null
  const close = () => {
    if (timer) { clearTimeout(timer); timer = null }
    el.classList.add('out')
    // 动画结束后移除；若浏览器不支持 transition 也保证最终移除
    const drop = () => el.parentNode && el.parentNode.removeChild(el)
    el.addEventListener('transitionend', drop, { once: true })
    setTimeout(drop, 400)
  }
  el.addEventListener('click', close)
  if (duration > 0) timer = setTimeout(close, duration)
  return close
}

export const toastError = (e) => toast(typeof e === 'string' ? e : (e?.message || '操作失败'), 'error')
export const toastOk = (m) => toast(m, 'ok')
