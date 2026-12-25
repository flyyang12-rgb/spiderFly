import { useVisibleTimer } from '../lib/useVisibleTimer.js'
import { controllerFetch, workspaceUpdated, lastUpdate, offline } from '../lib/connection.js'
import { computed, reactive, ref, watch } from 'vue'
import { baseNavItems, adminNavItems, managementTabs } from '../lib/constants'
import { request } from '../lib/api'
import { shanghaiDateKey } from '../lib/format.js'
import { emptyHistoryFilters } from '../features/executions/historyFilters.js'

export function createWorkspaceDataState() {
  const view = ref('overview')
  const managementTab = ref(managementTabs[0].id)
  const createObjectOpen = ref(false)
  const tasksLoaded = ref(false)
  const tasksLoadError = ref('')
  const remoteRunTarget = ref(null)
  const loading = ref(false)
  const settings = ref({})
  const saving = ref(false)
  const toast = reactive({ visible: false, type: 'success', title: '', message: '', sticky: false,
    actionLabel: '', action: null, onDismiss: null, remaining: 0 })
  return { view, managementTab, remoteRunTarget, loading, settings, saving, toast,
    createObjectOpen, tasksLoaded, tasksLoadError }
}

export function useWorkspaceData({
  activeExecutions,
  aiOpen,
  aiSourceThread,
  changePasswordOpen,
  deletingTask,
  deletingUser,
  detail,
  editingUser,
  executionFilters,
  executionHistory,
  executionHistoryError,
  executionHistoryLoading,
  executionHistoryPage,
  executionHistoryTotal,
  executions,
  isAdmin,
  loadExecutionHistory,
  loading,
  managementTab,
  me,
  remoteRunTarget,
  saving,
  settings,
  stoppingExecution,
  taskModalOpen,
  tasks,
  toast,
  userEditForm,
  users,
  view,
  createObjectOpen,
  tasksLoaded,
  tasksLoadError,
  resetCreateSession,
  resetExecutionSession,
  resetTaskSession,
  resetEgoProfiles,
}) {
  let toastTimer = 0
  const toastQueue = []

  let sessionGeneration = 0
  let loadGeneration = 0
  let disposed = false

  function invalidateRequests() {
    sessionGeneration += 1
    loadGeneration += 1
    stopPolling()
    currentLoad?.controller.abort()
    currentLoad = null
    historySnapshot = undefined
    loading.value = false
  }

  function currentRequest(owner, session, generation) {
    return !disposed && Boolean(owner) && me.value === owner && session === sessionGeneration && generation === loadGeneration
  }

  const navItems = computed(() => [
    baseNavItems[0],
    baseNavItems[1],
    { id: 'local-automations', label: '影刀看板', mark: 'L' },
    ...(isAdmin.value
      ? adminNavItems
      : [
          { id: 'runtime', label: '运行记录', mark: 'R' },
          { id: 'ego-profiles', label: 'Ego 账号', mark: 'E' },
        ]),
  ])

  const pageTitle = computed(
    () => navItems.value.find((item) => item.id === view.value)?.label || 'SpiderFly',
  )

  function displayToast(notice) {
    window.clearTimeout(toastTimer)
    Object.assign(toast, notice, { visible: true, remaining: toastQueue.length })
    if (!toast.sticky) toastTimer = window.setTimeout(dismissToast, 3600)
  }

  function showToast(type, title, message = '', options = {}) {
    const notice = { type, title, message, target: options.target || null, singleLine: Boolean(options.singleLine), sticky: Boolean(options.sticky),
      actionLabel: options.actionLabel || '', action: options.action || null,
      onDismiss: options.onDismiss || null }
    if (toast.visible && toast.sticky) {
      toastQueue.push(notice)
      toast.remaining = toastQueue.length
    } else {
      if (toast.visible) {
        const previousDismiss = toast.onDismiss
        toast.onDismiss = null
        previousDismiss?.()
      }
      displayToast(notice)
    }
  }

  function dismissToast() {
    window.clearTimeout(toastTimer)
    const onDismiss = toast.onDismiss
    toast.onDismiss = null
    onDismiss?.()
    if (toastQueue.length) displayToast(toastQueue.shift())
    else Object.assign(toast, { visible: false, target: null, action: null, onDismiss: null, remaining: 0 })
  }

  function openToastAction() {
    toast.action?.()
    dismissToast()
  }

  function clearSharedData() {
    invalidateRequests()
    runRevision.value = null
    lastUpdate.value = null
    window.clearTimeout(toastTimer)
    toastQueue.length = 0
    Object.assign(toast, { visible: false, target: null, action: null, onDismiss: null, remaining: 0 })
    resetCreateSession?.()
    resetExecutionSession?.()
    resetTaskSession?.()
    resetEgoProfiles?.()
    createObjectOpen.value = false
    tasksLoaded.value = false
    tasksLoadError.value = ''
    saving.value = false
    aiOpen.value = false
    aiSourceThread.value = null
    taskModalOpen.value = false
    deletingTask.value = null
    stoppingExecution.value = null
    editingUser.value = null
    deletingUser.value = null
    userEditForm.password = ''
    userEditForm.confirm_password = ''
    tasks.value = []
    executions.value = []
    executionHistory.value = []
    executionHistoryTotal.value = 0
    executionHistoryPage.value = 1
    Object.assign(executionFilters, emptyHistoryFilters())
    users.value = []
    settings.value = {}
    detail.value = null
    managementTab.value = managementTabs[0].id
    if (remoteRunTarget) remoteRunTarget.value = null
  }

  function handleSessionExpired() {
    me.value = null
    clearSharedData()
    showToast('error', '登录已过期', '请重新登录后继续使用')
  }

  // The navigation badge is shared. Everything else belongs to the visible page.
  const scope = computed(() => view.value === 'management' ? managementTab.value : view.value)
  let currentLoad
  let historySnapshot
  const runRevision = ref(null)
  const poll = useVisibleTimer(resumed => {
    if (!offline.value) loadAll({ quiet: true, periodic: !resumed })
  })

  async function readWorker(signal) {
    const response = await controllerFetch('/health', { cache: 'no-store', signal })
    if (!response.ok) throw new Error('主控状态暂时不可用')
    return (await response.json()).queue_worker
  }

  function refreshAfterReconnect() {
    if (!document.hidden) return loadAll({ quiet: true })
    poll.schedule(0)
    return false
  }

  async function loadAll({ quiet = false, includeAdmin = true, periodic = false } = {}) {
    if (!me.value || disposed) return
    stopPolling()
    currentLoad?.controller.abort()
    if (!quiet) loading.value = true
    const owner = me.value
    const session = sessionGeneration
    const generation = ++loadGeneration
    const controller = new AbortController()
    const page = scope.value
    currentLoad = { controller, page }
    const current = () => currentRequest(owner, session, generation) && scope.value === page
    const read = path => request(path, { signal: controller.signal })
    try {
      const trackRuns = page === 'runtime' || ['overview','tasks'].includes(page) || tasks.value.length > 0
      const reads = { executions: read(trackRuns
        ? '/executions?limit=100&history_snapshot=true' : '/executions?limit=100') }
      if (['overview', 'tasks'].includes(page)) reads.tasks = read('/tasks')
      if (page === 'tasks') reads.worker = readWorker(controller.signal)
      if (!periodic && includeAdmin && isAdmin.value && page === 'services') reads.users = read('/users')
      const results = await Promise.allSettled(Object.values(reads))
      if (!current()) return
      const failed = results.filter(result => result.status === 'rejected')
      if (failed.some(result => result.reason?.status === 401)) {
        handleSessionExpired()
        return
      }
      const data = Object.fromEntries(Object.keys(reads).map((key, i) => [key, results[i]]))
      if (data.tasks) {
        tasksLoaded.value = Array.isArray(data.tasks.value)
        tasksLoadError.value = tasksLoaded.value ? '' : data.tasks.reason?.message || '单任务响应不完整，请重试读取'
        if (tasksLoaded.value) tasks.value = data.tasks.value
      }
      const payload = data.executions.value
      const recent = Array.isArray(payload) ? payload : payload?.items
      const hasExecutions = Array.isArray(recent)
      if (hasExecutions) {
        executions.value = recent
        // A single revision check covers local runs and Agent reports. Unchanged
        // queue polls don't need to read all pages of the day's history again.
        if (trackRuns) runRevision.value = JSON.stringify([payload.remote_revision,
          recent.map(r => [r.id, r.status, r.started_at, r.ended_at])])
      }
      if (data.worker) settings.value.queue_worker = hasExecutions ? data.worker.value : undefined
      if (Array.isArray(data.users?.value)) users.value = data.users.value
      const updated = !failed.length && hasExecutions && (!data.tasks || tasksLoaded.value)
      if (updated) workspaceUpdated()
      if (failed.length && !quiet) showToast('error', '部分数据暂时没有载入', failed.map(result => result.reason?.message || '连接失败').join('；'))

      if (page === 'runtime') {
        // The opt-in snapshot also changes when only an Agent reports progress.
        // A new Beijing day changes relative dates even if no run changed overnight.
        const snapshot = hasExecutions ? JSON.stringify([shanghaiDateKey(Date.now()), payload]) : undefined
        const outsideWindow = hasExecutions && executionHistory.value.some(row =>
          ['pending', 'running', 'preparing', 'stopping', 'uncertain'].includes(row.status) &&
          (row.kind === 'remote' || !recent.some(item => item.id === row.id)))
        if (!periodic || !hasExecutions || snapshot !== historySnapshot || outsideWindow || executionHistoryError.value) {
          await loadExecutionHistory({ reuseFilters: true, quiet: periodic || historySnapshot !== undefined || executionHistory.value.length > 0 })
          if (current() && !executionHistoryLoading.value && !executionHistoryError.value) historySnapshot = snapshot
        }
      }
      return updated
    } catch (error) {
      if (!current() || error.name === 'AbortError') return
      if (error.status === 401) handleSessionExpired()
      else if (!quiet) showToast('error', '数据暂时没有载入', error.message)
    } finally {
      if (currentLoad?.controller === controller) currentLoad = null
      if (current()) { loading.value = false; schedulePoll() }
    }
  }

  function schedulePoll() {
    if (!me.value || disposed || offline.value) return
    const page = scope.value
    if (page === 'runtime' && activeExecutions.value.length) poll.schedule(1200)
    else if (['tasks', 'runtime'].includes(page)) poll.schedule(5000)
    else poll.schedule(15000)
  }

  watch(scope, page => {
    historySnapshot = undefined
    if (!me.value || disposed || currentLoad?.page === page) return
    // Login and starting a run can already have initiated the new page's read.
    if (document.hidden) poll.schedule(0)
    else if (!offline.value) loadAll({ quiet: true })
  })

  function navigateTo(target, tab = null) {
    if (target === 'runtime' && isAdmin.value) {
      managementTab.value = 'runtime'
      view.value = 'management'
      return
    }
    if (target === 'ego-profiles' && isAdmin.value) {
      managementTab.value = 'ego-profiles'
      view.value = 'management'
      return
    }
    if (target === 'management' && ['ai', 'settings', 'users'].includes(tab)) tab = 'services'
    if (target === 'management' && tab === 'apps') { openCreate({ preserveDraft: true }); return }
    if (target === 'management' && !isAdmin.value) {
      if (tab === 'runtime') { view.value = 'runtime'; return }
      if (tab === 'ego-profiles') { view.value = 'ego-profiles'; return }
      view.value = 'overview'
      showToast('error', '此区域仅管理员可用', '普通成员可使用工作台、Python 任务、影刀看板、运行记录和 Ego 账号')
      return
    }
    if (target === 'management' && managementTabs.some((item) => item.id === tab)) managementTab.value = tab
    view.value = target
  }

  function openCreate({ preserveDraft = false } = {}) {
    if (!isAdmin.value) { showToast('error', '请联系管理员新建任务'); return }
    if (!preserveDraft) resetCreateSession?.()
    view.value = 'tasks'
    createObjectOpen.value = true
  }

  function handleKeydown(event) {
    if (event.key !== 'Escape') return
    if (event.defaultPrevented || event.target?.closest?.('.ui-dialog') || detail.value || stoppingExecution.value) return
    if (saving.value) return
    taskModalOpen.value = false
    deletingTask.value = null
    changePasswordOpen.value = false
    if (!toast.sticky) dismissToast()
  }

  function stopPolling() {
    poll.stop()
  }

  function dispose() {
    disposed = true
    invalidateRequests()
    stopPolling()
    window.clearTimeout(toastTimer)
  }

  watch(me, (owner, previous) => { if (owner !== previous) clearSharedData() }, { flush: 'sync' })

  return {
    navItems,
    runRevision,
    pageTitle,
    showToast,
    dismissToast,
    openToastAction,
    clearSharedData,
    handleSessionExpired,
    loadAll,
    refreshAfterReconnect,
    schedulePoll,
    navigateTo,
    openCreate,
    handleKeydown,
    stopPolling,
    dispose,
  }
}
