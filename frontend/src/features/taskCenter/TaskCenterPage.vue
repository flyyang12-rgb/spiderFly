<script setup>
import { offline } from '../../lib/connection.js'
import UiSelect from '../../components/UiSelect.vue'
import { computed, ref, watch } from 'vue'
import { useWorkspaceContext } from '../../workspace/context'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import { useToday } from '../../workspace/useToday'
import { entryTime } from '../../lib/today'
import { nextRunText, taskOwnerKey, triggerDetail, triggerLabel } from '../../lib/format'
import { projectUrl } from '../localAutomations/watches'
import HarnessIcon from '../localAutomations/HarnessIcon.vue'
import PlanToolbar from '../../components/PlanToolbar.vue'
import PlanTable from '../../components/PlanTable.vue'
import PlanTableNames from '../../components/PlanTableNames.vue'
import CreationDialog from './CreationDialog.vue'
import TaskHostStatus from './TaskHostStatus.vue'
import TaskDetailDrawer from './TaskDetailDrawer.vue'
import HostsPage from '../hosts/HostsPage.vue'
import { taskDetailFields } from './taskDescription'

const { me, isAdmin, tasks, tasksLoaded, tasksLoadError,
  createObjectOpen, filters, ownerOptions, triggerOptions, envStatusLabel, statusLabel,
  loadAll, resetFilters, openCreate, openEdit, taskIsActive, viewTaskExecution, runTask, toggleTask,
  deletingTask, rebuildTaskEnvironment } = useWorkspaceContext()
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
const tabs = computed(() => {
  const enabled = tasks.value.filter(t => t.enabled).length
  return [['all','全部',tasks.value.length], ['enabled','已启用',enabled], ['disabled','已停用',tasks.value.length-enabled]]
})
const periods = [['all','全部周期'], ['daily','每日'], ['weekly','每周'], ['monthly','每月'], ['manual','手动']]
const info = task => today.python.get(task.id)
function openDetail(row, log = false) {
  openRun.value = log ? info(row).run : null
  detailId.value = row.id
}
function setPeriod(value) {
  errorsOnly.value = false
  filters.trigger_type = value
}
const targetFilter = ref('all')
const activeFilterCount = computed(() => Number(targetFilter.value !== 'all')
  + Number(Boolean(filters.name.trim())) + Number(filters.trigger_type !== 'all')
  + Number(filters.enabled !== 'all') + Number(filters.owner !== 'all'))
const advancedFiltersActive = computed(() => targetFilter.value !== 'all' || filters.owner !== 'all'
  || !periods.some(([id]) => id === filters.trigger_type))
const expandedRow = ref('')
const expandedFields = computed(() => {
  const row = tasks.value.find(task => task.id === expandedRow.value)
  return row ? taskDetailFields(row) : {}
})
const projectLink = computed(() => projectUrl(expandedFields.value.project))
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
  for (const task of tasks.value) {
    if (targetFilter.value !== 'all' && String(task.target_host_id || 'local') !== targetFilter.value) continue
    if (query && ![task.name, ...info(task).tables].some(t => t.toLowerCase().includes(query))) continue
    if (errorsOnly.value && !info(task).issue) continue
    if (filters.trigger_type !== 'all' && task.trigger_type !== filters.trigger_type) continue
    if (filters.enabled !== 'all' && Boolean(task.enabled) !== (filters.enabled === 'enabled')) continue
    if (filters.owner !== 'all' && taskOwnerKey(task) !== filters.owner) continue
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
      :issue-count="today.ready ? today.issues.tasks : undefined"
      placeholder="搜索任务名称或表名" :refreshing="refreshBusy"
      @period="setPeriod" @issues="errorsOnly ? setPeriod('all') : today.go('tasks','issues')" @refresh="refreshAll">
      <button class="center-icon" type="button" title="更多筛选" aria-label="更多筛选" :aria-expanded="filtersExpanded"
        :class="{ selected: advancedFiltersActive || filtersExpanded }" @click="filtersExpanded=!filtersExpanded">
        <WorkspaceIcon name="settings"/>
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
      <label class="filter-field"><span>归属人</span><UiSelect v-model="filters.owner" label="归属人" :options="[{value:'all',label:'全部'}, ...ownerOptions]" /></label>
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
                <HarnessIcon family="python" /><span>{{ row.name }}</span>
              </button>
            </th>
            <td class="plan-time">
              <button class="auto-status" @click="openDetail(row,true)" :title="info(row).resolved ? ('已标记已处理' + (info(row).resolved.note ? '：' + info(row).resolved.note : '')) : (info(row).hint || '查看今日运行记录')">
                <span class="run-badge" :class="info(row).resolved ? 'resolved' : info(row).issue ? 'failed' : (info(row).run?.status || 'neutral')">{{ today.ready ? info(row).label : '—' }}</span>
                <time v-if="info(row).time" class="status-time">{{ entryTime(info(row)) }}</time>
              </button>
            </td>
            <td class="program-cell"><PlanTableNames :tables="info(row).tables" @open="openDetail(row)" /></td>
            <td class="host-cell"><TaskHostStatus :task="row" /></td>
            <td class="actions-cell"><div class="center-object-actions">
              <button v-if="taskIsActive(row)" type="button" class="row-action accent" @click="showActiveRun(row)">{{ row.active_remote_run_id && !isAdmin ? '查看详情' : '查看运行' }}</button>
              <button v-else-if="info(row).issue" class="row-action accent" @click="openDetail(row,true)">{{ info(row).run.kind === 'remote' && !isAdmin ? '查看详情' : '查看日志' }}</button>
              <button v-else-if="!row.enabled" class="row-action accent" :disabled="offline" @click="toggleTask(row)">启用</button>
              <button v-else type="button" class="row-action accent" :disabled="offline || (!row.enabled || (row.target_host_id ? !isAdmin : row.environment_status !== 'ready'))" @click="runTask(row)">
                <svg width="13" height="13" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M4 3.6a1 1 0 0 1 1.5-.87l7.3 4.4a1 1 0 0 1 0 1.74l-7.3 4.4a1 1 0 0 1-1.5-.87Z" /></svg>运行
              </button>
              <button class="row-action quiet" type="button" :disabled="offline || taskIsActive(row)" @click="openEdit(row)">编辑</button>
              <button class="row-action quiet" type="button" :aria-expanded="expandedRow === row.id" @click="expandedRow = expandedRow === row.id ? '' : row.id">{{ expandedRow === row.id ? '收起' : '更多' }}</button>
            </div></td>
          </tr>
          <tr v-if="expandedRow === row.id" class="plan-expanded"><td colspan="6">
            <div class="plan-details">
              <p v-if="row.environment_status === 'failed' && row.environment_error" class="center-description danger-text">{{ row.environment_error }}</p>
              <div class="plan-bottom">
                <div class="center-object-facts">
                  <button class="plan-state" :class="{ enabled: row.enabled }" type="button" role="switch" :aria-checked="row.enabled" :aria-label="row.name + '启用状态'" @click="toggleTask(row)" :disabled="offline"><i></i>{{ row.enabled ? '已启用' : '已停用' }}</button>
                  <span class="fact-item"><em class="fact-label">执行程序</em><code class="fact-code">{{ row.project_entry || row.script_filename || '—' }}</code></span>
                  <span class="fact-item"><em class="fact-label">下次执行</em><span class="fact-value next-run">{{ nextRunText(row) }}</span></span>
                  <span v-if="!row.target_host_id && row.environment_status !== 'ready'" class="fact-item"><span class="fact-value">{{ envStatusLabel(row.environment_status) }}</span></span>
                  <span class="fact-item"><em class="fact-label">归属人</em><span class="fact-value">{{ row.created_by_name || '系统迁移' }}</span></span>
                  <span v-if="row.last_status && !info(row).run" class="fact-item"><em class="fact-label">最近</em><span class="fact-value">{{ statusLabel(row.last_status) }}</span></span>
                </div>
                <div v-if="isAdmin" class="center-more-actions">
                  <a v-if="projectLink" class="text-button project-link" :href="projectLink" :title="expandedFields.project">
                    <WorkspaceIcon name="folder" />打开项目
                  </a>
                  <button v-else class="text-button" type="button" :disabled="offline || taskIsActive(row)" @click="openEdit(row)">
                    {{ expandedFields.project ? '补全路径' : '设置目录' }}
                  </button>
                  <button v-if="row.environment_status === 'failed'" class="text-button" type="button" @click="rebuildTaskEnvironment(row)" :disabled="offline">修复环境</button>
                  <button class="text-button danger-text" type="button" @click="deletingTask = row" :disabled="offline">删除</button>
                </div>
              </div>
            </div>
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
.task-center-page { min-width:0; grid-template-columns:minmax(0,1fr); gap:0 }
.center-icon.selected {color:var(--brand);background:var(--brand-soft)}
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

.center-object-actions .quiet { border-color: transparent; background: transparent; color: var(--ink); }
.center-object-actions [aria-expanded]::after {
  content: ''; width: 6px; height: 6px; margin: -3px 2px 0 1px; transform: rotate(45deg);
  border: solid currentColor; border-width: 0 1.5px 1.5px 0;
}
.center-object-actions [aria-expanded="true"] { background: var(--brand-soft); color: var(--brand-strong); }
.center-object-actions [aria-expanded="true"]::after { margin-top: 3px; transform: rotate(225deg); }
.center-object-actions button:disabled { color: var(--faint); cursor: not-allowed; }
.center-object-actions .accent:disabled { background: var(--surface-subtle); border-color: var(--border); }
.plan-details { display: grid; gap: 10px; padding: 2px 0; }
.plan-expanded { display:block; background:var(--surface-subtle); border-top:1px solid var(--border-soft) }
.plan-expanded > td { display:block; padding:12px var(--board-gutter) }
.plan-expanded:hover { background: var(--surface-subtle) !important; }
.center-description { margin: 0; color: var(--ink); font-size: 13.5px; line-height: 21px; overflow-wrap: anywhere; }
.plan-bottom { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px 20px; }
.center-object-facts { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 18px; color: var(--muted); font-size: 13px; overflow-wrap: anywhere; }
.fact-label { font-style: normal; color: var(--muted); }
.fact-item { display: inline-flex; align-items: center; gap: 6px; }
.fact-value { color: var(--ink); font-variant-numeric: tabular-nums; }
.fact-code { font: 12.5px Consolas, monospace; color: var(--ink); background: #edf2ee; padding: 1px 6px; border-radius: 5px; }
.project-link { display: inline-flex; align-items: center; gap: 5px; text-decoration: none; }
.project-link svg { width: 15px; height: 15px; }
.center-more-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-left: auto; }
.center-feedback { padding: 12px 14px; border: 1px solid var(--border); border-radius: 8px; color: var(--muted); font-size: var(--workspace-body); line-height: 20px; overflow-wrap: anywhere; }
.center-feedback.error { border-color: #f0c2b7; background: var(--coral-soft); color: #ad4935; }
.center-feedback.success { border-color: #c9e2d2; background: var(--brand-soft); color: var(--brand-strong); }
@media(max-width:640px){
  .center-filter-bar .filter-field {flex:1 1 100%}
}
</style>
