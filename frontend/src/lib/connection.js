import { ref } from 'vue'

export const offline = ref(false)
export const checking = ref(false)
export const lastUpdate = ref(null)
export const recovered = ref('')
const pending = new Set()
let probe
let retryTimer
let hideTimer
let refreshWorkspace
let revision = 0

// Only the shared workspace refresh can advance the displayed data timestamp.
export function workspaceUpdated() {
  if (!offline.value) lastUpdate.value = new Date()
}

function goOffline() {
  if (offline.value) return
  offline.value = true
  revision++
  recovered.value = ''
  clearTimeout(hideTimer)
  retryTimer = setTimeout(checkConnection, 5000)
}

async function resume() {
  const generation = ++revision
  clearTimeout(retryTimer)
  offline.value = false
  for (const wake of [...pending]) wake()
  const updated = await refreshWorkspace?.()
  if (revision !== generation) return
  recovered.value = updated ? '已恢复连接，数据已更新' : '已恢复连接'
  hideTimer = setTimeout(() => { recovered.value = '' }, 3000)
}

// Coalesce simultaneous failures. A broken endpoint must not disable other pages.
export function checkConnection() {
  if (probe) return probe
  clearTimeout(retryTimer)
  checking.value = true
  const generation = revision
  probe = (async () => {
    try {
      const response = await fetch('/health', { cache: 'no-store', signal: AbortSignal.timeout(3000) })
      return response.ok && (await response.json())?.mode === 'shared-central-python'
    } catch { return false }
  })().then(reachable => {
    if (generation !== revision) return reachable
    if (reachable && offline.value) void resume()
    if (!reachable) {
      if (offline.value) retryTimer = setTimeout(checkConnection, 5000)
      else goOffline()
    }
    return reachable
  }).finally(() => { checking.value = false; probe = null })
  return probe
}

export function monitorConnection(refresh) {
  refreshWorkspace = refresh
  const online = () => { if (offline.value) checkConnection() }
  const visible = () => { if (!document.hidden) online() }
  window.addEventListener('offline', goOffline)
  window.addEventListener('online', online)
  document.addEventListener('visibilitychange', visible)
  return () => {
    revision++
    window.removeEventListener('offline', goOffline)
    window.removeEventListener('online', online)
    document.removeEventListener('visibilitychange', visible)
    clearTimeout(retryTimer)
    clearTimeout(hideTimer)
    refreshWorkspace = null
    for (const wake of [...pending]) wake(true)
  }
}

function waitForConnection(signal) {
  return new Promise((resolve, reject) => {
    const wake = (aborted = false) => {
      pending.delete(wake)
      signal?.removeEventListener('abort', wake)
      if (aborted) reject(new DOMException('请求已取消', 'AbortError'))
      else resolve()
    }
    if (signal?.aborted) return wake(true)
    pending.add(wake)
    signal?.addEventListener('abort', wake, { once: true })
  })
}

export async function controllerFetch(url, options = {}) {
  // Keep non-browser tests and the build independent of DOM lifecycle.
  if (!refreshWorkspace) return fetch(url, options)
  const read = ['GET', 'HEAD'].includes((options.method || 'GET').toUpperCase())
  const { signal } = options
  for (;;) {
    signal?.throwIfAborted()
    if (offline.value) {
      if (!read) throw new Error('主控连接中断，操作未提交')
      // Leave the existing view, filters and form data in place. Do not queue writes.
      await waitForConnection(signal)
      continue
    }
    const generation = revision
    let response
    try {
      const timeout = read && ['/api/tasks', '/api/auth/me'].includes(url) ? AbortSignal.timeout(10000) : null
      response = await fetch(url, timeout ? { ...options, signal: signal ? AbortSignal.any([signal, timeout]) : timeout } : options)
      if (![502, 503, 504].includes(response.status)) return response
    } catch (error) {
      if (signal?.aborted || error.name === 'AbortError' ||
          !(error instanceof TypeError || error.name === 'TimeoutError')) throw error
    }
    if (!offline.value && generation === revision && await checkConnection()) {
      if (response) return response
      throw new TypeError(read ? '本次读取失败，请重试' : '操作结果未确认，请先核对记录')
    }
    if (!read) throw new TypeError('操作结果未确认，连接恢复后请先核对记录')
  }
}
