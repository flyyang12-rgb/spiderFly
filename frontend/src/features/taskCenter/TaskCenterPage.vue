<script setup>
import { offline } from '../../lib/connection.js'
import UiSelect from '../../components/UiSelect.vue'
import { computed, ref, watch } from 'vue'
import { useWorkspaceContext } from '../../workspace/context'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import { useToday } from '../../workspace/useToday'
import { entryTime } from '../../lib/today'
import { tableLabel, nextRunText, taskOwnerKey, triggerDetail, triggerLabel } from '../../lib/format'
import { projectUrl } from '../localAutomations/watches'
import CreationDialog from './CreationDialog.vue'
import TaskHostStatus from './TaskHostStatus.vue'
import TaskDetailDrawer from './TaskDetailDrawer.vue'
import HostsPage from '../hosts/HostsPage.vue'
import { taskDetailFields } from './taskDescription'

const { me, isAdmin, tasks, tasksLoaded, tasksLoadError,
  createObjectOpen, filters, ownerOptions, triggerOptions, envStatusLabel, statusLabel,
  loadAll, resetFilters, openCreate, openAi, openEdit, taskIsActive, viewTaskExecution, runTask, toggleTask,
  deletingTask, rebuildTaskEnvironment } = useWorkspaceContext()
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
    <Teleport defer to="#workspace-tools">
      <div v-if="isAdmin" class="center-header-actions">
        <button class="button secondary compact" type="button" @click="openAi()" :disabled="offline">AI 创建</button>
        <button class="button primary compact" type="button" :disabled="offline" @click="openCreate()"><WorkspaceIcon name="add" />新建任务</button>
      </div>
    </Teleport>
    <div class="center-header">
      <nav class="center-tabs" aria-label="启用状态">
        <button v-for="[id,name,count] in tabs" :key="id" :aria-pressed="filters.enabled===id" :class="{active:filters.enabled===id}"
          @click="filters.enabled=id">{{ name }} <span>{{ count }}</span></button>
      </nav>
    </div>
    <div class="auto-toolbar">
      <div class="auto-periods" aria-label="执行周期">
        <button v-for="[id,name] in periods" :key="id" :aria-pressed="!errorsOnly && filters.trigger_type===id" @click="setPeriod(id)">{{ name }}</button>
        <button class="auto-fail" :aria-pressed="errorsOnly" @click="errorsOnly ? setPeriod('all') : today.go('tasks','issues')">异常 <b>{{ today.ready ? today.issues.tasks : '—' }}</b></button>
      </div>
      <div class="filter-tools">
        <label class="center-query"><WorkspaceIcon name="search" />
          <input v-model="filters.name" type="search" placeholder="搜索任务名称或表名" aria-label="搜索任务名称">
        </label>
        <UiSelect v-model="targetFilter" label="执行电脑" :options="[{value:'all',label:'执行电脑'},{value:'local',label:'主控部署机'}, ...targetOptions.map(([value,label]) => ({value,label}))]" />
        <button class="center-icon" type="button" title="更多筛选" aria-label="更多筛选" :aria-expanded="filtersExpanded" :class="{selected:filters.owner!=='all'||!periods.some(p=>p[0]===filters.trigger_type)}" @click="filtersExpanded=!filtersExpanded"><WorkspaceIcon name="settings"/></button>
        <button class="center-icon" type="button" title="刷新" aria-label="刷新" :disabled="offline || refreshBusy" @click="refreshAll"><WorkspaceIcon name="refresh"/></button>
      </div>
    </div>
    <div v-if="filtersExpanded" id="task-center-filters" class="filter-bar center-filter-bar">
      <label class="filter-field"><span>触发方式</span><UiSelect :model-value="filters.trigger_type" @update:model-value="setPeriod" label="触发方式" :options="[{value:'all',label:'全部'}, ...triggerOptions]" /></label>
      <label class="filter-field"><span>归属人</span><UiSelect v-model="filters.owner" label="归属人" :options="[{value:'all',label:'全部'}, ...ownerOptions]" /></label>
      <button class="button ghost compact" type="button" @click="resetCenterFilters">清空筛选（{{ activeFilterCount }}）</button>
    </div>
    <section class="panel center-objects">
      <div v-if="today.error" class="center-feedback error" role="alert">{{ today.error }}<button class="text-button" @click="refreshAll">重试</button></div>
      <div v-if="tasksLoadError || !tasksLoaded" class="center-feedback error" role="alert">{{ tasksLoadError ? '任务加载失败：' + tasksLoadError : '正在加载任务…' }}<span v-if="tasks.length">显示上次结果。</span><button class="text-button" type="button" :disabled="refreshBusy" @click="refreshAll">重试</button></div>
      <div v-if="rows.length" class="plan-scroll" tabindex="0" aria-label="任务计划表格">
        <table class="plans-table">
          <colgroup>
            <col class="trigger-col" /><col/><col class="time-col" /><col class="program-col" /><col class="host-col" /><col class="actions-col" />
          </colgroup>
          <thead><tr>
            <th scope="col" :aria-sort="ascending ? 'ascending' : 'descending'"><button class="sort" @click="ascending=!ascending">定时计划 {{ ascending ? '↑' : '↓' }}</button></th>
            <th scope="col">任务名称</th><th scope="col">今日运行</th><th scope="col">关联数据表</th><th scope="col">执行电脑</th><th scope="col">操作</th>
          </tr></thead>
          <tbody>
            <template v-for="row in rows" :key="row.id">
              <tr :class="{abnormal:info(row).issue}" :data-object-key="'task:' + row.id">
                <td class="trigger-cell" :title="'下次执行 ' + nextRunText(row)">{{ scheduleText(row) }}</td>
                <th scope="row" class="task-name-cell">
                  <button type="button" class="plan-name task-detail-link"
                    :title="row.name + ' · 查看任务详情'" aria-haspopup="dialog"
                    @click="openDetail(row)"><span>{{ row.name }}</span></button>
                </th>
                <td class="plan-time">
                  <button class="auto-status" @click="openDetail(row,true)" :title="info(row).resolved ? ('已标记已处理' + (info(row).resolved.note ? '：' + info(row).resolved.note : '')) : (info(row).hint || '查看今日运行记录')">
                    <span class="run-badge" :class="info(row).resolved ? 'resolved' : info(row).issue ? 'failed' : (info(row).run?.status || 'neutral')">{{ today.ready ? info(row).label : '—' }}</span>
                    <time v-if="info(row).time" class="status-time">{{ entryTime(info(row)) }}</time>
                  </button>
                </td>
                <td class="program-cell"><span class="plan-program" :title="info(row).tables.join('、')">{{ tableLabel(info(row).tables) || '—' }}</span></td>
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
                      <button class="text-button" type="button" @click="openAi(row)" :disabled="offline">AI 助手</button>
                      <button v-if="row.environment_status === 'failed'" class="text-button" type="button" @click="rebuildTaskEnvironment(row)" :disabled="offline">修复环境</button>
                      <button class="text-button danger-text" type="button" @click="deletingTask = row" :disabled="offline">删除</button>
                    </div>
                  </div>
                </div>
              </td></tr>
            </template>
          </tbody>
        </table>
      </div>
      <div v-else-if="complete" class="empty-state compact-empty">
        <strong>{{ tasks.length ? '没有匹配的任务' : '还没有任务' }}</strong>
        <button v-if="activeFilterCount || errorsOnly" type="button" class="text-button" @click="resetCenterFilters">清空筛选</button>
      </div>
    </section>
    <span v-if="showMatchCount" class="center-count" role="status">{{ complete ? '匹配' : '已加载' }} {{ rows.length }} 项</span>
    <CreationDialog v-if="createObjectOpen && isAdmin" @created="refreshAll" @view-existing="detailId = $event" />
    <TaskDetailDrawer v-if="detailTask" :key="detailTask.id" :task="detailTask" :initial-run="openRun"
      :next-run="nextRunText(detailTask)" @view-run="showActiveRun" @close="detailId = null; openRun=null" />
    <HostsPage v-if="isAdmin && remoteRunId" :key="remoteRunId" drawer-only :open-run-id="remoteRunId" @close="remoteRunId = null" />
  </section>
</template>

<style scoped>
.task-center-page { min-width: 0; grid-template-columns: minmax(0, 1fr); }
.task-center-page > .panel { min-width: 0; max-width: 100%; overflow: visible; }
.task-center-page {gap:0}
.filter-tools {display:flex;align-items:center;gap:8px}
.filter-tools {min-width:0;flex-wrap:wrap}
.filter-tools :deep(.ui-select) {width:130px}
.filter-tools .selected {color:var(--brand);background:var(--brand-soft)}
.center-filter-bar {display:flex;flex-wrap:wrap;align-items:end;gap:12px;padding:14px;background:white;border-radius:10px;margin-bottom:16px}
.center-filter-bar .filter-field {min-width:160px}
.sort,.auto-periods button,.auto-status {padding:0;border:none;background:none;font:inherit;cursor:pointer;color:inherit}
.auto-periods button {padding:6px 12px}
.task-center-page .center-objects {overflow:hidden}
.plans-table :deep(button.task-host) {background:none;border:none;padding:0}
.plans-table .center-object-actions [aria-expanded]::after {border-color:currentColor}
.plans-table .auto-status {font-size:14px}
.plans-table th:last-child {text-align:right}
.plans-table .abnormal {background:#fff9f7}
.plans-table .plan-program {font:13px Consolas,monospace}
.plans-table .row-action {border:0;background:none;color:var(--brand-strong);min-width:0}
.plans-table .row-action[aria-expanded] {color:var(--muted)}
.plans-table .task-detail-link::after {display:none}
@media(max-width:780px){.filter-tools .center-query{flex:1 1 100%}.center-header-actions .button{font-size:13px;min-height:34px;padding-inline:9px}}
.center-objects > .center-feedback { margin: 12px 18px; }
.center-filter-bar input, .center-filter-bar select { font-size: var(--workspace-body, 13px); }
.center-count { color: var(--muted); font-size: var(--workspace-caption, 12px); }
.center-header-actions, .center-object-actions { display: flex; align-items: center; gap: 8px; }
.plan-scroll { max-width: 100%; container-type: inline-size; }
.plans-table { width: 100%; table-layout: fixed; border-collapse: collapse; text-align: left; font-size: var(--workspace-body); }
/* 任务名称使用余下空间，操作列按“查看运行、编辑、更多”预留。 */
.program-col { width: 15%; }
.trigger-col { width: 13%; }

.time-col { width: 15%; }
.host-col { width: 12.5%; }
.actions-col { width: 190px; }
.plans-table :deep(.task-host) { max-width: 100%; margin: 0; }
.plans-table th, .plans-table td { padding: 12px; border-bottom: 1px solid var(--border-soft); }
.plans-table :is(th, td):first-child { padding-left: 20px; }
.plans-table :is(th, td):last-child { padding-right: 20px; }
.plans-table thead th { height: 47px; font-size: 13px; font-weight: 400; background: #f0f4f1; color: var(--muted); white-space: nowrap; }
.plans-table tbody th { background: transparent; color: var(--ink); font-weight: 400; }
.plans-table tbody td { height: 68px; }
.plans-table tbody tr:last-child > * { border-bottom: 0; }
.plans-table tbody tr:hover { background: #fafbf9; }
.plan-name, .plan-program { display: inline-block; max-width: 100%; vertical-align: middle; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.plan-name { font-size: 15px; font-weight: 500; }
.task-name-cell { position: relative; }
.task-detail-link {
  margin: 0; padding: 0; border: 0; background: transparent; text-align: left; cursor: pointer;
  color: var(--ink); max-width: calc(100% - 18px);
}
.task-detail-link > span { display: block; overflow: hidden; text-overflow: ellipsis; }
.task-detail-link::before { content: ''; position: absolute; inset: 0; }
.task-detail-link::after {
  content: ''; position: absolute; top: 50%; right: 16px; width: 7px; height: 7px;
  border: solid var(--faint); border-width: 1.5px 1.5px 0 0; transform: translateY(-50%) rotate(45deg);
}
.task-detail-link:is(:hover, :focus-visible) { color: var(--brand-strong); }
.task-detail-link:is(:hover, :focus-visible)::after { border-color: currentColor; }
.plan-program { color: var(--muted); font-size: 14px; }
.trigger-cell { font-size: 14px; text-wrap: balance; }
.plans-table .plan-state { width: max-content; white-space: nowrap; }
.plan-time, .center-object-actions { white-space: nowrap; }
.plan-time { font-size: 14px; font-variant-numeric: tabular-nums; }
.center-object-actions { justify-content: flex-end; gap: 4px; }
.center-object-actions .row-action { padding-inline: 6px; }
.center-object-actions .accent { min-width: 72px; }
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
.plan-expanded { background: var(--surface-subtle); }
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
@container (max-width: 1100px) {
  .plans-table :is(th, td) { padding-inline: 8px; }
  .plans-table :is(th, td):first-child { padding-left: 16px; }
  .plans-table :is(th, td):last-child { padding-right: 12px; }
  .actions-col { width: 180px; }
  .trigger-col { width: 14%; }
  .time-col { width: 16%; }
  .host-col { width: 11.5%; }
  .plan-time, .plan-program, .trigger-cell { font-size: 13px; }
}
@container (width < 960px) {
  .plans-table, .plans-table tbody { display: block; }
  .plans-table thead, .plans-table colgroup { display: none; }
  .plans-table tbody tr {
    display: grid; align-items: center; padding: 14px 16px; gap: 6px 16px;
    grid-template-columns: minmax(0, 1fr) 190px 122px 180px;
    grid-template-areas: "name trigger host actions" "program time . actions";
    border-bottom: 1px solid var(--border-soft);
  }
  .plans-table tbody tr:last-child { border-bottom: 0; }
  .plan-scroll .plans-table tbody tr > :is(th, td) { min-width: 0; height: auto; padding: 0; border: 0; }
  .task-name-cell { grid-area: name; }
  .program-cell { grid-area: program; }
  .trigger-cell { grid-area: trigger; }

  .host-cell { grid-area: host; }
  .actions-cell { grid-area: actions; }
  .plan-time { grid-area: time; color: var(--muted); }
  .plan-time {display:flex;gap:8px;align-items:center}
  .plan-time::before { content: '今日运行 '; }
  .plans-table tbody .plan-expanded { grid-template: auto / minmax(0, 1fr); }
}
@container (max-width: 740px) {
  .plans-table tbody tr {
    grid-template-columns: minmax(0, 1fr) minmax(88px, 35%);
    grid-template-areas: "name name" "program program" "trigger host" "time time" "actions actions";
  }
  .plan-name { white-space: normal; overflow-wrap: anywhere; line-height: 1.5; }
  .host-cell { text-align: right; }
  .center-object-actions { justify-content: flex-start; gap: 12px; margin-top: 5px; }
}
</style>
