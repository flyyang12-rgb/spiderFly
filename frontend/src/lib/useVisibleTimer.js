import { onBeforeUnmount, onMounted } from 'vue'
import { offline } from './connection.js'

// Only arm the next read after the previous one settles. A hidden tab remembers
// one pending refresh, regardless of how many intervals it missed.
export function useVisibleTimer(refresh) {
  let timer
  let pending = false
  let disposed = false

  function stop() {
    window.clearTimeout(timer)
    pending = false
  }

  function run(resumed) {
    if (!pending || document.hidden || disposed) return
    stop()
    refresh(resumed)
  }

  function schedule(delay) {
    if (disposed) return
    stop()
    pending = true
    if (!document.hidden) timer = window.setTimeout(() => run(false), delay)
  }

  function visibilityChanged() {
    if (document.hidden) window.clearTimeout(timer)
    else run(true)
  }

  onMounted(() => document.addEventListener('visibilitychange', visibilityChanged))
  onBeforeUnmount(() => {
    disposed = true
    stop()
    document.removeEventListener('visibilitychange', visibilityChanged)
  })
  return { schedule, stop }
}

export function useVisibleInterval(refresh, delay) {
  const timer = useVisibleTimer(async () => {
    try {
      if (!offline.value) await refresh()
    } finally {
      timer.schedule(delay)
    }
  })
  onMounted(() => timer.schedule(delay))
}
