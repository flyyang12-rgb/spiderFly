import { computed, reactive, ref } from 'vue'
import { triggerConfig, taskOwnerKey, taskOwnerName } from '../../lib/format'
import { triggerOptions } from '../../lib/constants'
import { emptyPlan, validatePlan } from '../../lib/plans'
import { request } from '../../lib/api'

function isVersionConflict(error) {
  return error.status === 409 && error.message.includes('其他伙伴修改')
}

function taskSettings(task) {
  return JSON.stringify({
    id: task.id, app_id: task.app_id,
    name: task.name || '', description: task.description || '',
    timeout_seconds: task.timeout_seconds ?? 600,
    enabled: Boolean(task.enabled),
    target_host_id: task.target_host_id ?? null,
    ego_profiles: [...(task.ego_profiles || [])],
    trigger_type: task.trigger_type, trigger_config: task.trigger_config || {},
  }, (_key, value) => value && typeof value === 'object' && !Array.isArray(value)
    ? Object.fromEntries(Object.entries(value).sort(([left], [right]) => left.localeCompare(right)))
    : value)
}

function manualRequestId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  return 'task-manual-' + [...bytes].map((byte) => byte.toString(16).padStart(2, '0')).join('')
}

export function createTasksState() {
  const tasks = ref([])
  const taskModalOpen = ref(false)
  const editingTask = ref(null)
  const deletingTask = ref(null)
  const targetHosts = ref([])
  const targetHostsLoading = ref(false)
  const filters = reactive({ name: '', enabled: 'all', trigger_type: 'all', owner: 'all' })
  const taskForm = reactive({
    name: '',
    description: '',
    app_id: '',
    timeout_seconds: 600,
    enabled: true,
    trigger_type: 'manual',
    interval_value: 30,
    interval_unit: 'minutes',
    target_host_id: '',
    ego_profiles: [],
    daily_time: '09:00',
    weekly_days: [1],
    weekly_time: '09:00',
    cron_expression: '0 9 * * *',
    monthly_day: 1,
    monthly_time: '09:00',
  })
  return { tasks, taskModalOpen, editingTask, deletingTask, targetHosts, targetHostsLoading, filters, taskForm }
}

export function useTasks({
  deletingTask,
  detail,
  editingTask,
  executions,
  filters,
  isAdmin,
  loadAll,
  handleSessionExpired,
  me,
  navigateTo,
  openExecution,
  remoteRunTarget,
  saving,
  showToast,
  taskForm,
  taskIsActive,
  taskModalOpen,
  tasks,
  targetHosts,
  targetHostsLoading,
  trackRun,
}) {
  const pendingRuns = new Map()
  let sessionGeneration = 0
  let editorGeneration = 0
  let hostRequest = 0
  const controllers = new Set()

  function operation() {
    const owner = me.value
    const generation = sessionGeneration
    return () => Boolean(owner) && me.value === owner && generation === sessionGeneration
  }
  async function api(path, options = {}) {
    const controller = new AbortController()
    controllers.add(controller)
    try { return await request(path, { ...options, signal: controller.signal }) }
    finally { controllers.delete(controller) }
  }
  function reportError(error, title) {
    if (error.name === 'AbortError') return
    if (error.status === 401) handleSessionExpired?.()
    else showToast('error', title, error.message)
  }
  function resetTaskSession() {
    sessionGeneration++
    editorGeneration++
    for (const controller of controllers) controller.abort()
    controllers.clear()
    pendingRuns.clear()
    targetHosts.value = []
    targetHostsLoading.value = false
    saving.value = false
    taskModalOpen.value = false
    editingTask.value = null
    deletingTask.value = null
    resetFilters()
    Object.assign(taskForm, { name: '', description: '', app_id: '', target_host_id: '', ego_profiles: [], ...emptyPlan() })
  }
  const manualTasks = computed(() =>
    tasks.value.filter((task) => task.enabled && task.trigger_type === 'manual'),
  )

  const ownerOptions = computed(() => {
    const owners = new Map()
    const currentUserValue = me.value?.id ? 'user:' + me.value.id : ''
    if (currentUserValue) owners.set(currentUserValue, {
      value: currentUserValue, label: (me.value.display_name || me.value.username) + '（我）',
    })
    for (const task of tasks.value) {
      const value = taskOwnerKey(task)
      if (owners.has(value)) continue
      owners.set(value, { value, label: taskOwnerName(task) })
    }
    if (!owners.has(filters.owner) && filters.owner !== 'all') {
      owners.set(filters.owner, { value: filters.owner, label: '此负责人暂无任务' })
    }
    return [...owners.values()].sort((left, right) => {
      if (left.value === currentUserValue) return -1
      if (right.value === currentUserValue) return 1
      if (left.value === 'legacy') return 1
      if (right.value === 'legacy') return -1
      return left.label.localeCompare(right.label, 'zh-CN')
    })
  })

  const filteredTasks = computed(() =>
    tasks.value.filter((task) => {
      const taskName = String(task.name || '').toLowerCase()
      const nameMatch = !filters.name.trim() || taskName.includes(filters.name.trim().toLowerCase())
      const enabledMatch =
        filters.enabled === 'all' || Boolean(task.enabled) === (filters.enabled === 'enabled')
      const triggerMatch = filters.trigger_type === 'all' || task.trigger_type === filters.trigger_type
      const ownerMatch = filters.owner === 'all' || taskOwnerKey(task) === filters.owner
      return nameMatch && enabledMatch && triggerMatch && ownerMatch
    }),
  )

  function openCreate() {
    if (isAdmin.value) {
      navigateTo('management', 'apps')
      return
    }
    showToast('error', '请联系管理员创建任务')
  }

  function openEdit(task) {
    if (!me.value || saving.value) return
    if (taskIsActive(task)) {
      showToast('error', '任务正在排队或运行', '当前只能停用任务，完成后才能修改其他内容')
      return
    }
    editingTask.value = task
    editorGeneration++
    const config = task.trigger_config || {}
    Object.assign(taskForm, {
      name: task.name || '',
      description: task.description || '',
      app_id: task.app_id || '',
      timeout_seconds: 600,
      enabled: Boolean(task.enabled),
      trigger_type: triggerOptions.some((item) => item.value === task.trigger_type)
        ? task.trigger_type
        : 'manual',
      target_host_id: task.target_host_id ? String(task.target_host_id) : '',
      ego_profiles: [...(task.ego_profiles || [])],
      interval_value: config.value ?? 30,
      interval_unit: config.unit || 'minutes',
      daily_time: config.time || '09:00',
      weekly_days: [...(config.weekdays || [1])],
      weekly_time: config.time || '09:00',
      monthly_day: config.day || 1,
      monthly_time: config.time || '09:00',
      saved_trigger_type: task.trigger_type === 'manual' ? 'daily' : task.trigger_type,
      cron_expression: task.trigger_type === 'cron' ? config.expression || '' : '0 9 * * *',
    })
    taskModalOpen.value = true
    loadTargetHosts()
  }

  async function loadTargetHosts({ quiet = false } = {}) {
    if (!isAdmin.value || targetHostsLoading.value) return
    const sequence = ++hostRequest
    if (!quiet) targetHostsLoading.value = true
    const current = operation()
    try {
      const result = await api('/hosts')
      if (current() && sequence === hostRequest) targetHosts.value = result
    } catch (error) {
      if (!current() || sequence !== hostRequest) return
      targetHosts.value = targetHosts.value.map(host => ({ ...host, state: 'unknown' }))
      if (!quiet || error.status === 401) reportError(error, '宿主机列表载入失败')
    } finally {
      if (!quiet && current() && sequence === hostRequest) targetHostsLoading.value = false
    }
  }

  function taskPayload() {
    const payload = {
      name: taskForm.name.trim(),
      description: taskForm.description.trim(),
      timeout_seconds: 600,
      enabled: taskForm.enabled,
      trigger_type: taskForm.trigger_type,
      trigger_config: triggerConfig(taskForm),
      ego_profiles: [...(taskForm.ego_profiles || [])],
    }
    if (isAdmin.value) payload.target_host_id = taskForm.target_host_id ? Number(taskForm.target_host_id) : null
    if (editingTask.value) payload.version = editingTask.value.version
    return payload
  }

  async function saveTask() {
    if (!me.value || saving.value) return
    if (!taskForm.name.trim()) {
      showToast('error', '请填写任务名称')
      return
    }
    const planError = validatePlan(taskForm, Boolean(taskForm.target_host_id))
    if (planError) {
      showToast('error', planError)
      return
    }
    saving.value = true
    const validSession = operation()
    const editor = editorGeneration
    const current = () => validSession() && editor === editorGeneration
    const originalSettings = editingTask.value ? taskSettings(editingTask.value) : null
    const taskId = editingTask.value?.id
    const payload = taskPayload()
    try {
      const method = editingTask.value ? 'PATCH' : 'POST'
      const path = editingTask.value ? '/tasks/' + editingTask.value.id : '/tasks'
      try {
        await api(path, { method, body: JSON.stringify(payload) })
      } catch (error) {
        if (!originalSettings || !isVersionConflict(error) || !current()) throw error
        const latest = (await api('/tasks')).find(task => task.id === taskId)
        if (!current()) return
        // A code-version activation changes the revision without changing these
        // settings. Retry once only when no saved setting would be overwritten.
        if (!latest || taskSettings(latest) !== originalSettings || latest.version <= payload.version) throw error
        await api(path, { method, body: JSON.stringify({ ...payload, version: latest.version }) })
      }
      if (!current()) return
      taskModalOpen.value = false
      showToast('success', '任务已更新')
      await loadAll({ quiet: true, includeAdmin: false })
    } catch (error) {
      if (!current() || error.name === 'AbortError') return
      if (isVersionConflict(error)) {
        showToast('error', '这项任务已被其他人修改', '输入已保留，请核对最新设置后重新编辑')
      } else {
        reportError(error, '保存失败')
      }
    } finally {
      if (current()) saving.value = false
    }
  }

  async function runTask(task) {
    if (!me.value) return
    const current = operation()
    try {
      const requestId = pendingRuns.get(task.id) || manualRequestId()
      pendingRuns.set(task.id, requestId)
      const result = await api('/tasks/' + task.id + '/run', {
        method: 'POST', body: JSON.stringify({ request_id: requestId }),
      })
      if (!current()) return
      pendingRuns.delete(task.id)
      if (result?.run_type === 'remote') {
        trackRun?.('remote', result.remote_run_id, task.name)
        showToast('success', '任务已提交到 ' + result.target_host_name,
          result.waiting_reason || '只会在这台电脑执行，不会转到主控部署机')
        if (isAdmin.value) {
          detail.value = null
          remoteRunTarget.value = result.remote_run_id
        }
        await loadAll({ quiet: true, includeAdmin: false })
        return
      }
      const position = result?.queue_position
      trackRun?.('local', result.execution_id, task.name)
      showToast(
        'success',
        position ? '任务已加入主控部署机队列' : '已提交到主控部署机',
        position ? '当前排在第 ' + position + ' 位' : '主控部署机会按顺序执行',
      )
      remoteRunTarget.value = null
      if (result?.execution_id) openExecution?.({ id: result.execution_id, task_name: task.name })
      await loadAll({ quiet: true, includeAdmin: false })
    } catch (error) {
      if (current()) reportError(error, '无法运行任务')
    }
  }

  async function toggleTask(task) {
    if (!me.value) return
    const current = operation()
    try {
      await api('/tasks/' + task.id, {
        method: 'PATCH',
        body: JSON.stringify({ enabled: !Boolean(task.enabled), version: task.version }),
      })
      if (!current()) return
      showToast('success', task.enabled ? '任务已停用' : '任务已启用')
      await loadAll({ quiet: true, includeAdmin: false })
    } catch (error) {
      if (!current() || error.name === 'AbortError') return
      if (error.status === 409 && error.message.includes('其他伙伴修改')) {
        showToast('error', '状态已被其他人更新', '页面已自动刷新')
      } else reportError(error, '状态更新失败')
      await loadAll({ quiet: true, includeAdmin: false })
    }
  }

  async function transferTask(taskId, ownerId, revision) {
    if (!me.value || !isAdmin.value) return false
    const current = operation()
    try {
      const task = await api('/tasks/' + taskId + '/transfer', {
        method: 'POST', body: JSON.stringify({ owner_id: Number(ownerId), owner_revision: revision }),
      })
      if (!current()) return false
      // The transfer response is authoritative for ownership only. Keep live run and host state intact.
      const row = tasks.value.find(item => item.id === taskId)
      if (row && row.owner_revision <= task.owner_revision) {
        row.owner_id = task.owner_id
        row.owner_name = task.owner_name
        row.owner_revision = task.owner_revision
      }
      const hidden = filters.owner !== 'all' && filters.owner !== taskOwnerKey(task)
      showToast('success', '负责人已更改为' + taskOwnerName(task),
        hidden ? '取消负责人筛选后可查看这项任务' : '')
      void loadAll({ quiet: true, includeAdmin: false })
      return true
    } catch (error) {
      if (!current()) return false
      reportError(error, '转交失败')
      if ([404, 409].includes(error.status)) await loadAll({ quiet: true, includeAdmin: false })
      return false
    }
  }

  async function confirmDelete() {
    if (!deletingTask.value || !isAdmin.value) return
    const current = operation()
    const target = deletingTask.value
    try {
      await api('/tasks/' + target.id, { method: 'DELETE' })
      if (!current() || deletingTask.value !== target) return
      if (editingTask.value?.id === target.id) taskModalOpen.value = false
      showToast('success', '任务已彻底删除', '程序、独立环境和运行记录已清理')
      deletingTask.value = null
      await loadAll({ quiet: true, includeAdmin: false })
    } catch (error) {
      if (current() && deletingTask.value === target) reportError(error, '删除失败')
    }
  }

  function toggleWeekday(day) {
    taskForm.weekly_days = taskForm.weekly_days.includes(day)
      ? taskForm.weekly_days.filter((item) => item !== day)
      : [...taskForm.weekly_days, day].sort()
  }

  function resetFilters() {
    Object.assign(filters, { name: '', enabled: 'all', trigger_type: 'all', owner: 'all' })
  }

  return {
    manualTasks,
    ownerOptions,
    filteredTasks,
    openCreate,
    openEdit,
    taskPayload,
    saveTask,
    runTask,
    toggleTask,
    confirmDelete,
    transferTask,
    toggleWeekday,
    resetFilters,
    loadTargetHosts,
    resetTaskSession,
  }
}
