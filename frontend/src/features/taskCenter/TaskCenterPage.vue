<script setup>
import { offline } from '../../lib/connection.js'
import UiSelect from '../../components/UiSelect.vue'
import { computed, ref, watch } from 'vue'
import { useWorkspaceContext } from '../../workspace/context'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import { useToday } from '../../workspace/useToday'
import { entryTime, taskListTime } from '../../lib/today'
import { nextRunText, taskOwnerKey, taskListName, triggerDetail, triggerLabel } from '../../lib/format'
import TaskResponsibility from './TaskResponsibility.vue'
import HarnessIcon from '../localAutomations/HarnessIcon.vue'
import PlanToolbar from '../../components/PlanToolbar.vue'
import PlanTable from '../../components/PlanTable.vue'
import PlanRunBadge from '../../components/PlanRunBadge.vue'
import PlanTableNames from '../../components/PlanTableNames.vue'
import CreationDialog from './CreationDialog.vue'
import TaskHostStatus from './TaskHostStatus.vue'
import TaskDetailDrawer from './TaskDetailDrawer.vue'
import HostsPage from '../hosts/HostsPage.vue'

const { me, isAdmin, tasks, tasksLoaded, tasksLoadError,
  createObjectOpen, filters, ownerOptions, triggerOptions,
  loadAll, resetFilters, openCreate, openEdit, taskIsActive, viewTaskExecution, runTask } = useWorkspaceContext()
const page = ref(1)
const refreshBusy = ref(false)
const today = useToday()
const ascending = ref(true)
const errorsOnly = ref(false)
const filtersExpanded = ref(false)
const openRun = ref(null)
const remoteRunId = ref(null)
function showActiveRun(row) {
  if (!row.active_remote_run_id) return viewTaskExecution(row)
  if (!isAdmin.value) return openDetail(row)
  remoteRunId.value = row.active_remote_run_id
}
const mine = computed({
  get: () => filters.owner === 'user:' + me.value?.id,
  set: checked => { filters.owner = checked ? 'user:' + me.value.id : 'all' },
})
const ownerTasks = computed(() => filters.owner === 'all'
  ? tasks.value : tasks.value.filter(task => taskOwnerKey(task) === filters.owner))
const tabs = computed(() => {
  const total = ownerTasks.value.length
  const enabled = ownerTasks.value.filter(t => t.enabled).length
  return [['all','全部',total], ['enabled','已启用',enabled], ['disabled','已停用',total-enabled]]
})
const periods = [['all','全部周期'], ['daily','每日'], ['weekly','每周'], ['monthly','每月'], ['manual','手动']]
const info = task => today.python.get(task.id)
const issueCount = computed(() => ownerTasks.value.filter(task => info(task).issue).length)
function openDetail(row, log = false) {
  openRun.value = log ? info(row).run : null
  detailId.value = row.id
}
function showIssues() {
  const owner = filters.owner
  resetCenterFilters()
  filters.owner = owner
  errorsOnly.value = true
}
function setPeriod(value) {
  errorsOnly.value = false
  filters.trigger_type = value
}
const targetFilter = ref('all')
const activeFilterCount = computed(() => Number(targetFilter.value !== 'all')
  + Number(Boolean(filters.name.trim())) + Number(filters.trigger_type !== 'all')
  + Number(filters.enabled !== 'all') + Number(filters.owner !== 'all'))
const advancedFiltersActive = computed(() => targetFilter.value !== 'all' || (filters.owner !== 'all' && !mine.value)
  || !periods.some(([id]) => id === filters.trigger_type))
const expandedRow = ref('')
const detailId = ref(null)
const detailTask = computed(() => detailId.value === null ? null : tasks.value.find(task => task.id === detailId.value))
watch(detailTask, task => { if (!task) detailId.value = null })
const targetOptions = computed(() => {
  const options = new Map()
  for (const task of tasks.value) {
    if (task.target_host_id) options.set(String(task.target_host_id), task.target_host_name || '宿主机 #' + task.target_host_id)
  }
  return [...options].sort((a, b) => nameCollator.compare(a[1], b[1]))
})
const nameCollator = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' })
const complete = computed(() => tasksLoaded.value && !tasksLoadError.value)
const rows = computed(() => {
  const query = filters.name.trim().toLowerCase()
  const items = []
  for (const task of ownerTasks.value) {
    if (targetFilter.value !== 'all' && String(task.target_host_id || 'local') !== targetFilter.value) continue
    if (query && ![task.name, ...info(task).tables, ...(task.ego_profiles || [])].some(t => t.toLowerCase().includes(query))) continue
    if (errorsOnly.value && !info(task).issue) continue
    if (filters.trigger_type !== 'all' && task.trigger_type !== filters.trigger_type) continue
    if (filters.enabled !== 'all' && Boolean(task.enabled) !== (filters.enabled === 'enabled')) continue
    items.push(task)
  }
  return items.sort((a,b) => {
    const left = a.trigger_config?.time || '', right = b.trigger_config?.time || ''
    return Number(!!right) - Number(!!left) || (ascending.value ? 1 : -1) * left.localeCompare(right)
      || nameCollator.compare(a.name, b.name) || a.id - b.id
  })
})
watch([targetFilter, errorsOnly, ascending, () => filters.name, () => filters.enabled,
  () => filters.owner, () => filters.trigger_type], () => { page.value = 1 })
watch(page, () => { expandedRow.value = '' })
watch(rows, list => {
  if (expandedRow.value && !list.some(row => row.id === expandedRow.value)) expandedRow.value = ''
})
watch(() => today.intent, intent => {
  if (intent?.target !== 'tasks') return
  resetCenterFilters()
  errorsOnly.value = intent.action === 'issues'
  today.intent = null
}, { immediate:true })
const showMatchCount = computed(() => rows.value.length && (!complete.value || errorsOnly.value ||
  activeFilterCount.value > Number(filters.enabled !== 'all')))
function scheduleText(object) {
  if (object.trigger_type === 'manual') return '手动'
  if (object.trigger_type === 'cron') return triggerLabel('cron')
  return triggerDetail(object).replace(/^每天/, '每日').replace(/^周/, '每周')
}
async function refreshAll() {
  if (refreshBusy.value) return
  refreshBusy.value = true
  try { await Promise.all([loadAll({ quiet: true, includeAdmin: false }), today.refresh()]) }
  finally { refreshBusy.value = false }
}
function resetCenterFilters() {
  page.value = 1
  errorsOnly.value = false
  resetFilters()
  targetFilter.value = 'all'
}
watch(me, (user, previous) => {
  if (!user || user.id !== previous?.id || user.role !== previous?.role) {
    detailId.value = null
    remoteRunId.value = null
  }
}, { flush: 'sync' })
</script>

<template>
  <section class="view-stack task-center-page">
    <PlanToolbar v-model:tab="filters.enabled" v-model:query="filters.name" :tabs="tabs" tab-label="启用状态"
      :periods="periods" :period="filters.trigger_type" :errors-only="errorsOnly"
      :issue-count="today.ready ? issueCount : undefined"
      placeholder="搜任务名、表名或 Ego" :refreshing="refreshBusy"
      @period="setPeriod" @issues="errorsOnly ? setPeriod('all') : showIssues()" @refresh="refreshAll">
      <template #before-search>
        <label class="mine-filter"><input v-model="mine" type="checkbox">只看我的</label>
      </template>
      <button class="center-icon" type="button" title="更多筛选" aria-label="更多筛选" :aria-expanded="filtersExpanded"
        :class="{ selected: advancedFiltersActive || filtersExpanded }" @click="filtersExpanded=!filtersExpanded">
        <WorkspaceIcon name="settings"/>筛选
      </button>
      <button v-if="isAdmin" class="button primary compact" type="button" :disabled="offline" @click="openCreate()">
        <WorkspaceIcon name="add" />新建任务
      </button>
    </PlanToolbar>
    <div v-if="filtersExpanded" id="task-center-filters" class="filter-bar center-filter-bar">
      <label class="filter-field"><span>执行电脑</span>
        <UiSelect v-model="targetFilter" label="执行电脑" :options="[{value:'all',label:'全部电脑'},{value:'local',label:'主控部署机'}, ...targetOptions.map(([value,label]) => ({value,label}))]" />
      </label>
      <label class="filter-field"><span>触发方式</span><UiSelect :model-value="filters.trigger_type" @update:model-value="setPeriod" label="触发方式" :options="[{value:'all',label:'全部'}, ...triggerOptions]" /></label>
      <label class="filter-field"><span>负责人</span><UiSelect v-model="filters.owner" label="负责人" :options="[{value:'all',label:'全部'}, ...ownerOptions]" /></label>
      <button class="button ghost compact" type="button" @click="resetCenterFilters">清空筛选（{{ activeFilterCount }}）</button>
    </div>
    <PlanTable v-model:page="page" v-model:ascending="ascending" :rows="rows" class="center-objects"
      label="Python 任务" name-label="任务名称" machine-label="执行电脑">
      <template #notice>
        <div v-if="today.error" class="center-feedback error" role="alert">{{ today.error }}<button class="text-button" @click="refreshAll">重试</button></div>
        <div v-if="tasksLoadError || !tasksLoaded" class="center-feedback error" role="alert">{{ tasksLoadError ? '任务加载失败：' + tasksLoadError : '正在加载任务…' }}<span v-if="tasks.length">显示上次结果。</span><button class="text-button" type="button" :disabled="refreshBusy" @click="refreshAll">重试</button></div>
      </template>
      <template #default="{ rows: pageRows }">
        <template v-for="row in pageRows" :key="row.id">
          <tr class="auto-line auto-row" :class="{abnormal:info(row).issue}" :data-object-key="'task:' + row.id">
            <td class="trigger-cell" :title="scheduleText(row) + ' · 下次执行 ' + nextRunText(row)">{{ scheduleText(row) }}</td>
            <th scope="row" class="task-name-cell">
              <button type="button" class="auto-title plan-name task-detail-link"
                :title="row.name + ' · 查看任务详情'" aria-haspopup="dialog"
                @click="openDetail(row)">
                <HarnessIcon family="python" /><span>{{ taskListName(row) }}</span>
              </button>
            </th>
            <td class="plan-time">
              <button class="auto-status" @click="openDetail(row,true)" :title="info(row).resolved ? ('已标记已处理' + (info(row).resolved.note ? '：' + info(row).resolved.note : '')) : (info(row).hint || (entryTime(info(row)) + ' 查看今日运行记录').trim())">
                <PlanRunBadge :entry="info(row)" :disabled="!row.enabled" :ready="today.ready" />
                <time v-if="taskListTime(row, info(row))" class="status-time">{{ entryTime(info(row)) }}</time>
              </button>
            </td>
            <td class="program-cell"><PlanTableNames :tables="info(row).tables" @open="openDetail(row)" /></td>
            <td class="host-cell"><TaskHostStatus :task="row" /></td>
            <td class="actions-cell"><div class="center-object-actions">
              <button v-if="taskIsActive(row)" type="button" class="row-action accent" @click="showActiveRun(row)">{{ row.active_remote_run_id && !isAdmin ? '查看详情' : '查看运行' }}</button>
              <button v-else-if="info(row).issue" class="row-action accent" @click="openDetail(row,true)">{{ info(row).run.kind === 'remote' && !isAdmin ? '查看详情' : '查看日志' }}</button>
              <button v-else type="button" class="row-action accent" :disabled="offline || (!row.enabled || (row.target_host_id ? !isAdmin : row.environment_status !== 'ready'))" @click="runTask(row)">
                <svg width="13" height="13" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M4 3.6a1 1 0 0 1 1.5-.87l7.3 4.4a1 1 0 0 1 0 1.74l-7.3 4.4a1 1 0 0 1-1.5-.87Z" /></svg>运行
              </button>
              <button class="row-action quiet" type="button" :disabled="offline || taskIsActive(row)" @click="openEdit(row)">编辑</button>
              <button class="row-action quiet" type="button" :aria-expanded="expandedRow === row.id" @click="expandedRow = expandedRow === row.id ? '' : row.id">{{ expandedRow === row.id ? '收起' : '更多' }}</button>
            </div></td>
          </tr>
          <tr v-if="expandedRow === row.id" class="plan-expanded"><td colspan="6">
            <TaskResponsibility :task="row" />
          </td></tr>
        </template>
      </template>
      <template #empty>
        <div v-if="complete" class="auto-empty">
          <strong>{{ tasks.length ? '没有匹配的任务' : '还没有任务' }}</strong>
          <button v-if="activeFilterCount || errorsOnly" type="button" class="text-button" @click="resetCenterFilters">清空筛选</button>
        </div>
      </template>
      <template v-if="showMatchCount" #count>
        <span class="center-count" role="status">{{ complete ? '匹配' : '已加载' }} {{ rows.length }} 项</span>
      </template>
    </PlanTable>
    <CreationDialog v-if="createObjectOpen && isAdmin" @created="refreshAll" @view-existing="detailId = $event" />
    <TaskDetailDrawer v-if="detailTask" :key="detailTask.id" :task="detailTask" :initial-run="openRun"
      :next-run="nextRunText(detailTask)" @view-run="showActiveRun" @close="detailId = null; openRun=null" />
    <HostsPage v-if="isAdmin && remoteRunId" :key="remoteRunId" drawer-only :open-run-id="remoteRunId" @close="remoteRunId = null" />
  </section>
</template>

<style scoped>
.task-center-page { min-width:0; grid-template-columns:minmax(0,1fr); gap:0; font-family:var(--list-text-font) }
.center-objects :deep(.auto-labels), .task-detail-link span { font-weight:500 }
.auto-row .trigger-cell, .auto-status .status-time, .center-objects :deep(.auto-tables), .center-objects :deep(.auto-pagination) {
  font-family:var(--list-data-font); font-variant-numeric:tabular-nums;
}
.auto-status .status-time { font-size:14px; font-weight:600; color:var(--ink) }
.center-objects :deep(.auto-tables) { font-size:14px }
@container (min-width:1101px) {
  .auto-row .trigger-cell, .auto-status .status-time { font-size:15px }
}
@container (max-width:740px) {
  .task-detail-link span { font-weight:600 }
}
.task-center-page .center-icon.selected {color:var(--brand);background:var(--brand-soft)}
.center-filter-bar {display:flex;flex-wrap:wrap;align-items:end;gap:12px;padding:14px;background:white;border-radius:10px;margin-bottom:16px}
.center-filter-bar .filter-field {min-width:160px}
.center-objects .center-feedback { margin: 12px 18px; }
.center-filter-bar input, .center-filter-bar select { font-size: var(--workspace-body, 13px); }
.center-count { color: var(--muted); font-size: var(--workspace-caption, 12px); }
.host-cell :deep(button.task-host) { max-width:100%; margin:0; background:none; border:none; padding:0; color:var(--muted) }
.task-detail-link { color:var(--ink) }
.center-object-actions .row-action {border:0;background:none;color:var(--brand-strong);min-width:0;padding-inline:4px}
.center-object-actions .row-action[aria-expanded] {color:var(--muted)}
.center-object-actions { display:flex; align-items:center; justify-content:flex-end; gap:4px; white-space:nowrap }
.center-object-actions .row-action.accent { width:76px; background:white; border:1px solid #cfe3d5 }
.abnormal .row-action.accent:enabled { color:#b63029; border-color:#efc8c4 }
.auto-row:has(.run-badge.running) .row-action.accent:enabled { color:#165db7; border-color:#c5d9ed }
.center-object-actions .row-action.accent:hover:enabled { background:color-mix(in srgb,currentColor 7%,white) }
.center-object-actions .row-action:disabled { color:var(--faint) }
.center-object-actions .row-action.accent:disabled { background:var(--surface-subtle); border-color:var(--border) }

.center-object-actions .quiet { border-color: transparent; background: transparent; color: var(--ink); }
.center-object-actions [aria-expanded]::after {
  content: ''; flex:none; width: 6px; height: 6px; margin: -3px 2px 0 1px; transform: rotate(45deg);
  border: solid currentColor; border-width: 0 1.5px 1.5px 0;
}
.center-object-actions [aria-expanded="true"] { background: var(--brand-soft); color: var(--brand-strong); }
.center-object-actions [aria-expanded="true"]::after { margin-top: 3px; transform: rotate(225deg); }
.mine-filter { display:inline-flex; gap:6px; align-items:center; white-space:nowrap; color:var(--muted); margin-left:auto; cursor:pointer; font-size:14px }
.mine-filter input { width:15px; height:15px; margin:0; accent-color:var(--brand); cursor:pointer }
.mine-filter:has(:checked) { color:var(--brand-strong) }
@media(max-width:900px){ .mine-filter { margin-left:0 } }
.plan-expanded { display:block; background:var(--surface-subtle); border-top:1px solid var(--border-soft) }
.plan-expanded > td { display:block; padding:8px var(--board-gutter) }
.plan-expanded:hover { background: var(--surface-subtle) !important; }
.center-feedback { padding: 12px 14px; border: 1px solid var(--border); border-radius: 8px; color: var(--muted); font-size: var(--workspace-body); line-height: 20px; overflow-wrap: anywhere; }
.center-feedback.error { border-color: #f0c2b7; background: var(--coral-soft); color: #ad4935; }
.center-feedback.success { border-color: #c9e2d2; background: var(--brand-soft); color: var(--brand-strong); }
@media(max-width:640px){
  .center-filter-bar .filter-field {flex:1 1 100%}
}
</style>
