import { computed, inject, onBeforeUnmount, provide, reactive, ref, watch } from 'vue'
import { request } from '../lib/api'
import { offline } from '../lib/connection'
import { shanghaiDateKey } from '../lib/format'
import { latestRuns, pythonEntry, automationEntry, resolutionKey, recoveryActive, recoveryOverridesIssue } from '../lib/today'
import { useVisibleInterval, useVisibleTimer } from '../lib/useVisibleTimer'
import { useWorkspaceContext } from './context'
import { useWatches, watchRows } from '../features/localAutomations/watches'

const key = Symbol('today')
export const useToday = () => inject(key)

export function provideToday({ me, tasks, runRevision, view, handleSessionExpired, navigateTo }) {
  const now = ref(Date.now())
  const day = computed(() => shanghaiDateKey(now.value))
  const items = ref([])
  const resolutions = ref(new Map())
  const resolvingKey = ref('')
  const recoveries = ref(new Map())
  const canLocalRerun = ref(false)
  const rerunningKey = ref('')
  const recoveryTimer = useVisibleTimer(refreshRecoveries)
  let recoveryRead, session = 0
  const ready = ref(false)
  const error = ref('')
  const intent = ref(null)
  // Keep only failure keys when leaving the page. A later stop or failure restores the sidebar count.
  const automationIssueKeys = ref([])
  const latest = computed(() => latestRuns(items.value, day.value))
  const python = computed(() => new Map(tasks.value.map(task =>
    [task.id, pythonEntry(task, latest.value.get(task.id), day.value, resolutions.value)])))
  const issues = computed(() => ({
    tasks: [...python.value.values()].filter(item => item.issue).length,
    'local-automations': automationIssueKeys.value.filter(key =>
      !resolutions.value.has(key) && !recoveryOverridesIssue(recoveries.value.get(key))).length,
  }))
  let controller, midnight
  function reset() {
    session++
    recoveryRead?.abort()
    recoveryRead = null
    recoveryTimer.stop()
    recoveries.value = new Map()
    canLocalRerun.value = false
    rerunningKey.value = ''
    controller?.abort()
    controller = null
    ready.value = false
    error.value = ''
    automationIssueKeys.value = []
    items.value = []
    resolutions.value = new Map()
    resolvingKey.value = ''
    intent.value = null
  }
  async function resolveIssue({ source, runKey, note = '', name = '' }) {
    const current = session
    const key = resolutionKey(source, runKey)
    if (!key || resolvingKey.value) return null
    resolvingKey.value = key
    try {
      const saved = await request('/issue-resolutions', {
        method: 'POST',
        body: JSON.stringify({ source, run_key: runKey, day: day.value, note, name }),
      })
      if (current !== session) return null
      const next = new Map(resolutions.value)
      next.set(key, saved)
      resolutions.value = next
      return saved
    } catch (e) {
      if (e.status === 401) handleSessionExpired()
      throw e
    } finally {
      if (current === session && resolvingKey.value === key) resolvingKey.value = ''
    }
  }
  async function undoResolveIssue({ source, runKey, name = '' }) {
    const current = session
    const key = resolutionKey(source, runKey)
    if (!key || resolvingKey.value) return false
    resolvingKey.value = key
    try {
      await request('/issue-resolutions/undo', {
        method: 'POST',
        body: JSON.stringify({ source, run_key: runKey, name }),
      })
      if (current !== session) return false
      const next = new Map(resolutions.value)
      next.delete(key)
      resolutions.value = next
      return true
    } catch (e) {
      if (e.status === 401) handleSessionExpired()
      throw e
    } finally {
      if (current === session && resolvingKey.value === key) resolvingKey.value = ''
    }
  }
  function scheduleRecoveries() {
    recoveryTimer.stop()
    if ([...recoveries.value.values()].some(recoveryActive)) recoveryTimer.schedule(3000)
  }
  async function refreshRecoveries() {
    if (recoveryRead || !me.value || document.hidden || offline.value) return
    const read = recoveryRead = new AbortController()
    try {
      const data = await request('/issue-recoveries?day=' + day.value, { signal: read.signal })
      if (read.signal.aborted || !Array.isArray(data?.items)) return
      canLocalRerun.value = data.can_local_rerun === true
      recoveries.value = new Map(data.items.map(item => [resolutionKey(item.source, item.run_key), item]))
    } catch (e) {
      if (read.signal.aborted) return
      if (e.status === 401) handleSessionExpired()
      else if (e.status === 403 || e.status === 404) canLocalRerun.value = false
    } finally {
      if (read === recoveryRead) {
        recoveryRead = null
        scheduleRecoveries()
      }
    }
  }
  async function changeRecovery(key, path, payload) {
    if (!key || rerunningKey.value || !canLocalRerun.value) return null
    const current = session
    rerunningKey.value = key
    try {
      const item = await request('/issue-recoveries/' + path, { method: 'POST', body: JSON.stringify(payload) })
      if (session !== current) return null
      // A list requested before the POST must not roll back the new attempt or stop.
      recoveryRead?.abort()
      recoveryRead = null
      recoveries.value.set(resolutionKey(item.source, item.run_key), item)
      scheduleRecoveries()
      return item
    } catch (e) {
      if (session !== current) return null
      if (e.status === 401) handleSessionExpired()
      else if (e.status === 409 || !e.status) refreshRecoveries()
      throw e
    } finally {
      if (session === current) rerunningKey.value = ''
    }
  }
  function startLocalYingdaoRerun({ source, runKey, appUuid, name }) {
    return changeRecovery(resolutionKey(source, runKey), 'local-yingdao',
      { source, run_key: runKey, app_uuid: appUuid, name, day: day.value })
  }
  function stopIssueRecovery(id) {
    const item = [...recoveries.value.values()].find(r => r.id === id)
    return changeRecovery(resolutionKey(item?.source, item?.run_key), id + '/stop')
  }
  async function recoveryLogs(id, cursor = 0) {
    const current = session
    try {
      const data = await request('/issue-recoveries/' + id + '/logs?cursor=' + cursor)
      return session === current ? data : null
    } catch (e) {
      if (session === current && e.status === 401) handleSessionExpired()
      throw e
    }
  }
  async function refresh() {
    now.value = Date.now()
    void refreshRecoveries()
    if (!me.value || !runRevision.value || offline.value || document.hidden) return
    controller?.abort()
    controller = new AbortController()
    const { signal } = controller
    const date = day.value
    const rows = []
    try {
      const resolutionPromise = request('/issue-resolutions?day=' + date, { signal }).catch(e => {
        if (e?.status === 401) throw e
        return null
      })
      for (let page = 1; ; page++) {
        const result = await request('/executions/history?host=all&date_basis=activity&date_from=' + date + '&date_to=' + date +
          '&page_size=100&page=' + page, { signal })
        if (signal.aborted || date !== day.value) return
        if (!Array.isArray(result?.items)) throw new Error('运行记录响应不完整')
        rows.push(...result.items)
        if (!result.items.length || rows.length >= result.total || result.items.length < 100) break
      }
      const resData = await resolutionPromise
      if (signal.aborted || date !== day.value) return
      items.value = rows
      if (Array.isArray(resData?.items)) {
        resolutions.value = new Map(resData.items.map(item => [resolutionKey(item.source, item.run_key), item]))
      }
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
    if (['local-automations', 'overview'].includes(target)) refreshRecoveries()
  })
  watch([runRevision, offline], () => refresh())
  useVisibleInterval(() => {
    now.value = Date.now()
    if (!controller && (error.value || !ready.value)) return refresh()
  }, 15000)
  onBeforeUnmount(() => { clearTimeout(midnight); controller?.abort(); recoveryRead?.abort(); session++ })
  function go(target, action) {
    intent.value = { target, action }
    navigateTo(target)
  }
  const today = reactive({
    now, day, ready, error, issues, python, items, resolutions, resolvingKey,
    intent, go, refresh, automationIssueKeys, resolveIssue, undoResolveIssue,
    recoveries, canLocalRerun, rerunningKey, startLocalYingdaoRerun, stopIssueRecovery, recoveryLogs,
  })
  provide(key, today)
  return today
}

// Desktop readers live only on the two pages displaying their data.
export function useAutomationRows() {
  const today = useToday()
  const { handleSessionExpired } = useWorkspaceContext()
  const cloud = useWatches(handleSessionExpired)
  const rows = computed(() =>
    cloud.watches.value
      .flatMap(w => watchRows(w, cloud.connected.value))
      .map(row => ({ ...row, today: automationEntry(row, today.day, today.resolutions, today.recoveries) })),
  )
  watch([rows, cloud.loaded], ([list, loaded]) => {
    if (list.length || loaded) {
      today.automationIssueKeys = list.filter(({ today: entry }) => entry.issue || entry.resolved || entry.recovered)
        .map(({ today: entry }) => resolutionKey(entry.issueSource, entry.issueRunKey))
    }
  })
  return { rows, cloud, today }
}
