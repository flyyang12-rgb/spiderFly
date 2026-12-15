import { computed, inject, onBeforeUnmount, provide, reactive, ref, watch } from 'vue'
import { request } from '../lib/api'
import { offline } from '../lib/connection'
import { shanghaiDateKey } from '../lib/format'
import { latestRuns, pythonEntry, automationEntry } from '../lib/today'
import { useVisibleInterval } from '../lib/useVisibleTimer'
import { useWorkspaceContext } from './context'
import { useLocalAutomations } from '../features/localAutomations/useLocalAutomations'
import { useWatches, watchRows, codexRow } from '../features/localAutomations/watches'

const key = Symbol('today')
export const useToday = () => inject(key)

export function provideToday({ me, tasks, runRevision, view, handleSessionExpired, navigateTo }) {
  const now = ref(Date.now())
  const day = computed(() => shanghaiDateKey(now.value))
  const items = ref([])
  const ready = ref(false)
  const error = ref('')
  const intent = ref(null)
  const automationIssues = ref(0)
  const latest = computed(() => latestRuns(items.value, day.value))
  const python = computed(() => new Map(tasks.value.map(task =>
    [task.id, pythonEntry(task, latest.value.get(task.id), day.value)])))
  const issues = computed(() => ({
    tasks: [...python.value.values()].filter(item => item.issue).length,
    'local-automations': automationIssues.value,
  }))
  let controller, midnight
  function reset() {
    controller?.abort()
    controller = null
    ready.value = false
    error.value = ''
    automationIssues.value = 0
    items.value = []
    intent.value = null
  }
  async function refresh() {
    now.value = Date.now()
    if (!me.value || !runRevision.value || offline.value || document.hidden) return
    controller?.abort()
    controller = new AbortController()
    const { signal } = controller
    const date = day.value
    const rows = []
    try {
      for (let page = 1; ; page++) {
        const result = await request('/executions/history?host=all&date_basis=activity&date_from=' + date + '&date_to=' + date +
          '&page_size=100&page=' + page, { signal })
        if (signal.aborted || date !== day.value) return
        if (!Array.isArray(result?.items)) throw new Error('运行记录响应不完整')
        rows.push(...result.items)
        if (!result.items.length || rows.length >= result.total || result.items.length < 100) break
      }
      items.value = rows
      ready.value = true
      error.value = ''
    } catch (e) {
      if (signal.aborted) return
      if (e.status === 401) handleSessionExpired()
      else error.value = '今日运行记录暂不可用'
    } finally {
      if (controller?.signal === signal) controller = null
    }
  }
  function resetDay() {
    clearTimeout(midnight)
    reset()
    if (!me.value) return
    midnight = setTimeout(() => { now.value = Date.now() },
      Date.parse(day.value + 'T00:00:00+08:00') + 86400000 - Date.now() + 50)
    refresh()
  }
  watch([me, day], resetDay, { immediate: true, flush: 'sync' })
  watch(view, target => {
    if (intent.value && intent.value.target !== target) intent.value = null
  })
  watch([runRevision, offline], () => refresh())
  useVisibleInterval(() => {
    now.value = Date.now()
    if (!controller && (error.value || !ready.value)) return refresh()
  }, 15000)
  onBeforeUnmount(() => { clearTimeout(midnight); controller?.abort() })
  function go(target, action) {
    intent.value = { target, action }
    navigateTo(target)
  }
  const today = reactive({ now, day, ready, error, issues, python, items, intent, go, refresh, automationIssues })
  provide(key, today)
  return today
}

// Desktop readers live only on the two pages displaying their data.
export function useAutomationRows() {
  const today = useToday()
  const { handleSessionExpired } = useWorkspaceContext()
  const local = useLocalAutomations(handleSessionExpired)
  const cloud = useWatches(handleSessionExpired)
  const rows = computed(() => [
    ...cloud.watches.value.flatMap(w => watchRows(w, cloud.connected.value)),
    ...(local.snapshot.value?.tasks || []).filter(t => t.source_id === 'codex').map(t => codexRow(t, local.snapshot.value.viewer)),
  ].map(row => ({ ...row, today: automationEntry(row, today.day) })))
  watch([rows, cloud.loaded, local.error, local.snapshot], ([list, loaded, error, snapshot]) => {
    if (list.length || (loaded && (snapshot || error))) today.automationIssues = list.filter(row => row.today.issue).length
  })
  return { rows, cloud, local, today }
}
