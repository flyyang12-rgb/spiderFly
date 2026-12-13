<script setup>
import { offline } from '../../lib/connection.js'
import UiSelect from '../../components/UiSelect.vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useWorkspaceContext } from '../../workspace/context'
import { formatTime, taskOwnerKey, triggerDetail, triggerLabel } from '../../lib/format'
import PlanEditor from '../schedule/PlanEditor.vue'
import CreationDialog from './CreationDialog.vue'
import TaskHostStatus from './TaskHostStatus.vue'
import TaskDetailDrawer from './TaskDetailDrawer.vue'

const { me, isAdmin, tasks, tasksLoaded, tasksLoadError,
  createObjectOpen, filters, ownerOptions, triggerOptions, envStatusLabel, statusLabel,
  loadAll, resetFilters, openCreate, openAi, openEdit, taskIsActive, viewTaskExecution, runTask, toggleTask,
  deletingTask, rebuildTaskEnvironment } = useWorkspaceContext()
const refreshBusy = ref(false)
const filterIsMobile = ref(false)
const filtersExpanded = ref(false)
let filterMedia = null
function updateFilterViewport(event) { filterIsMobile.value = event.matches }
onMounted(() => {
  if (typeof window.matchMedia !== 'function') return
  filterMedia = window.matchMedia('(max-width: 720px)')
  updateFilterViewport(filterMedia)
  if (filterMedia.addEventListener) filterMedia.addEventListener('change', updateFilterViewport)
  else filterMedia.addListener?.(updateFilterViewport)
})
onBeforeUnmount(() => {
  if (filterMedia?.removeEventListener) filterMedia.removeEventListener('change', updateFilterViewport)
  else filterMedia?.removeListener?.(updateFilterViewport)
  filterMedia = null
})
const targetFilter = ref('all')
const activeFilterCount = computed(() => Number(targetFilter.value !== 'all')
  + Number(Boolean(filters.name.trim())) + Number(filters.trigger_type !== 'all')
  + Number(filters.enabled !== 'all') + Number(filters.owner !== 'all'))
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
const planTarget = ref(null)
const nameCollator = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' })
const complete = computed(() => tasksLoaded.value && !tasksLoadError.value)
const rows = computed(() => {
  const query = filters.name.trim().toLowerCase()
  const items = []
  for (const task of tasks.value) {
    if (targetFilter.value !== 'all' && String(task.target_host_id || 'local') !== targetFilter.value) continue
    if (query && !String(task.name || '').toLowerCase().includes(query)) continue
    if (filters.trigger_type !== 'all' && task.trigger_type !== filters.trigger_type) continue
    if (filters.enabled !== 'all' && Boolean(task.enabled) !== (filters.enabled === 'enabled')) continue
    if (filters.owner !== 'all' && taskOwnerKey(task) !== filters.owner) continue
    items.push(task)
  }
  return items.sort((left, right) => nameCollator.compare(String(left.name || ''), String(right.name || ''))
    || left.id - right.id)
})
const countLabel = computed(() => complete.value ? `共 ${rows.value.length} 项` : `已加载 ${rows.value.length} 项`)
function scheduleText(object) {
  if (object.trigger_type === 'manual') return '手动'
  if (object.trigger_type === 'cron') return triggerLabel('cron')
  return triggerDetail(object)
}
function nextRunText(object) {
  if (!object.enabled || object.trigger_type === 'manual') return '—'
  if (object.next_run_at) return formatTime(object.next_run_at)
  if (object.first_environment_ready === 0 && !object.target_host_id) return '依赖准备中'
  return object.trigger_type === 'interval' ? '本次结束后计算' : '待计算'
}
async function refreshAll() {
  if (refreshBusy.value) return
  refreshBusy.value = true
  try { await loadAll({ quiet: true, includeAdmin: false }) }
  finally { refreshBusy.value = false }
}
function resetCenterFilters() {
  resetFilters()
  targetFilter.value = 'all'
}
function choosePlan(row) { planTarget.value = row.id }
watch(me, (user, previous) => {
  if (!user || user.id !== previous?.id || user.role !== previous?.role) {
    planTarget.value = null
    detailId.value = null
  }
}, { flush: 'sync' })
</script>

<template>
  <section class="view-stack task-center-page">
    <section class="panel center-objects">
      <header class="panel-heading">
        <div class="center-count" role="status">{{ countLabel }}</div>
        <div class="center-header-actions"><button v-if="isAdmin" class="button secondary compact" type="button" @click="openAi()" :disabled="offline">AI 创建</button><button v-if="isAdmin" class="button primary compact" type="button" :disabled="offline" @click="openCreate()">新建</button></div>
      </header>
      <div class="center-filter-region">
        <div v-if="filterIsMobile" class="center-mobile-filter-tools">
          <button class="button secondary compact" type="button" :aria-expanded="filtersExpanded" aria-controls="task-center-filters" @click="filtersExpanded = !filtersExpanded">{{ filtersExpanded ? '收起筛选' : '筛选' }}{{ activeFilterCount ? ' · ' + activeFilterCount : '' }}</button>
          <button class="button ghost compact" type="button" :disabled="offline || refreshBusy" @click="refreshAll">{{ refreshBusy ? '刷新中…' : '刷新' }}</button>
        </div>
        <div id="task-center-filters" class="filter-bar center-filter-bar" :hidden="filterIsMobile && !filtersExpanded">
          <label class="filter-field"><span>任务名称</span><input v-model="filters.name" type="search" placeholder="搜索任务名称" /></label>
          <label class="filter-field"><span>触发方式</span><UiSelect v-model="filters.trigger_type" label="触发方式" :options="[{value:'all',label:'全部'}, ...triggerOptions]" /></label>
          <label class="filter-field"><span>启用状态</span><UiSelect v-model="filters.enabled" label="启用状态" :options="[{value:'all',label:'全部状态'},{value:'enabled',label:'已启用'},{value:'disabled',label:'已停用'}]" /></label>
          <label class="filter-field"><span>归属人</span><UiSelect v-model="filters.owner" label="归属人" :options="[{value:'all',label:'全部'}, ...ownerOptions]" /></label>
          <label class="filter-field"><span>执行电脑</span><UiSelect v-model="targetFilter" label="执行电脑" :options="[{value:'all',label:'全部'},{value:'local',label:'主控部署机'}, ...targetOptions.map(([value,label]) => ({value,label}))]" /></label>
          <div class="filter-actions"><button v-if="!filterIsMobile" class="button secondary compact" type="button" :disabled="offline || refreshBusy" @click="refreshAll">{{ refreshBusy ? '刷新中…' : '刷新' }}</button><button class="button ghost compact" type="button" @click="resetCenterFilters">清空筛选</button></div>
        </div>
      </div>

      <div v-if="tasksLoadError || !tasksLoaded" class="center-feedback error" role="alert">{{ tasksLoadError ? '任务加载失败：' + tasksLoadError : '正在加载任务…' }}<span v-if="tasks.length">显示上次结果。</span><button class="text-button" type="button" :disabled="refreshBusy" @click="refreshAll">重试</button></div>
      <div v-if="rows.length" class="plan-scroll" tabindex="0" aria-label="任务计划表格">
        <table class="plans-table">
          <colgroup>
            <col />
            <col class="program-col" />
            <col class="trigger-col" />
            <col class="state-col" />
            <col class="time-col" />
            <col class="host-col" />
            <col class="actions-col" />
          </colgroup>
          <thead><tr><th scope="col">任务名称</th><th scope="col">执行程序</th><th scope="col">触发方式</th><th scope="col">启用状态</th><th scope="col">下次执行</th><th scope="col">执行电脑</th><th scope="col">操作</th></tr></thead>
          <tbody>
            <template v-for="row in rows" :key="row.id">
              <tr :data-object-key="'task:' + row.id">
                <th scope="row" class="task-name-cell">
                  <button type="button" class="plan-name task-detail-link"
                    :title="row.name + ' · 查看任务详情'" aria-haspopup="dialog"
                    @click="detailId = row.id"><span>{{ row.name }}</span></button>
                </th>
                <td class="program-cell"><span class="plan-program" :title="row.project_entry || row.script_filename">{{ row.project_entry || row.script_filename || '—' }}</span></td>
                <td class="trigger-cell">{{ scheduleText(row) }}</td>
                <td class="state-cell"><button class="plan-state" :class="{ enabled: row.enabled }" type="button" role="switch" :aria-checked="row.enabled" :aria-label="row.name + '启用状态'" @click="toggleTask(row)" :disabled="offline"><i></i>{{ row.enabled ? '已启用' : '已停用' }}</button></td>
                <td class="plan-time">{{ nextRunText(row) }}</td>
                <td class="host-cell"><TaskHostStatus :task="row" /></td>
                <td class="actions-cell"><div class="center-object-actions">
                  <button v-if="taskIsActive(row)" type="button" class="row-action accent" @click="viewTaskExecution(row)">查看运行</button>
                  <button v-else type="button" class="row-action accent" :disabled="offline || (!row.enabled || (row.target_host_id ? !isAdmin : row.environment_status !== 'ready'))" @click="runTask(row)">
                    <svg width="13" height="13" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M4 3.6a1 1 0 0 1 1.5-.87l7.3 4.4a1 1 0 0 1 0 1.74l-7.3 4.4a1 1 0 0 1-1.5-.87Z" /></svg>运行
                  </button>
                  <button class="row-action quiet" type="button" :disabled="offline || taskIsActive(row)" @click="openEdit(row)">编辑</button>
                  <button class="row-action quiet" type="button" :aria-expanded="expandedRow === row.id" @click="expandedRow = expandedRow === row.id ? '' : row.id">{{ expandedRow === row.id ? '收起' : '更多' }}</button>
                </div></td>
              </tr>
              <tr v-if="expandedRow === row.id" class="plan-expanded"><td colspan="7">
                <div class="plan-details">
                  <p v-if="row.description" class="center-description">{{ row.description }}</p>
                  <div class="center-object-facts">
                    <span>{{ row.target_host_id ? '运行时准备环境' : envStatusLabel(row.environment_status) }}</span>
                    <span>归属人：{{ row.created_by_name || '系统迁移' }}</span>
                    <span v-if="row.last_status">最近：{{ statusLabel(row.last_status) }}</span>
                  </div>
                  <p v-if="row.environment_status === 'failed' && row.environment_error" class="center-description danger-text">{{ row.environment_error }}</p>
                  <div v-if="isAdmin" class="center-more-actions">
                    <button class="text-button" type="button" @click="choosePlan(row)" :disabled="offline">设置定时</button>
                    <button class="text-button" type="button" @click="openAi(row)" :disabled="offline">AI 助手</button>
                    <button v-if="row.environment_status === 'failed'" class="text-button" type="button" @click="rebuildTaskEnvironment(row)" :disabled="offline">修复环境</button>
                    <button class="text-button danger-text" type="button" @click="deletingTask = row" :disabled="offline">删除</button>
                  </div>
                </div>
              </td></tr>
            </template>
          </tbody>
        </table>
      </div>
      <div v-else class="empty-state compact-empty"><strong>{{ !complete ? '暂无匹配结果' : tasks.length ? '没有匹配的记录' : '还没有任务' }}</strong><p>{{ !complete ? '加载未完成，请重试。' : tasks.length ? '请调整筛选条件。' : '点击“新建”，上传 Python 脚本或项目 ZIP。' }}</p></div>
    </section>
    <CreationDialog v-if="createObjectOpen && isAdmin" @created="refreshAll" @view-existing="detailId = $event" />
    <TaskDetailDrawer v-if="detailTask" :key="detailTask.id" :task="detailTask"
      :next-run="nextRunText(detailTask)" @close="detailId = null" />
    <PlanEditor v-if="planTarget" :task-id="planTarget" @close="planTarget = null" @saved="refreshAll" />
  </section>
</template>

<style scoped>
.task-center-page { min-width: 0; grid-template-columns: minmax(0, 1fr); }
.task-center-page > .panel { min-width: 0; max-width: 100%; overflow: visible; }
.center-objects > .panel-heading { min-height: 64px; padding: 14px 20px; border-bottom: 0; }
.center-filter-region { container-type: inline-size; border-top: 1px solid var(--border-soft); border-bottom: 1px solid var(--border-soft); }
.center-filter-bar { grid-template-columns: repeat(5, minmax(0, 1fr)) auto; gap: 12px; padding: 18px 20px 20px; }
.center-filter-bar .filter-actions { grid-column: auto; justify-content: flex-end; }
.center-filter-bar .filter-field > span { font-size: 13px; font-weight: 400; color: var(--muted); line-height: 20px; }
.center-filter-bar .filter-field { gap: 8px; }
.center-filter-bar .filter-field input { height: var(--control-height); }
.center-filter-bar :deep(.ui-select-trigger) { min-height: var(--control-height); height: var(--control-height); padding: 7px 11px; }
.center-filter-bar .filter-actions .button { min-height: var(--control-height); height: var(--control-height); font-size: 14px; }
.center-objects > .center-feedback { margin: 12px 18px; }
.center-mobile-filter-tools { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 12px 14px; }
.center-filter-bar[hidden] { display: none; }
.center-filter-bar input, .center-filter-bar select { font-size: var(--workspace-body, 13px); }
.center-count { color: var(--muted); font-size: var(--workspace-caption, 12px); }
.center-header-actions, .center-object-actions { display: flex; align-items: center; gap: 8px; }
.plan-scroll { max-width: 100%; container-type: inline-size; }
.plans-table { width: 100%; table-layout: fixed; border-collapse: collapse; text-align: left; font-size: var(--workspace-body); }
/* 任务名称使用余下空间，操作列按“查看运行、编辑、更多”预留。 */
.program-col { width: 15%; }
.trigger-col { width: 13%; }
.state-col { width: 10%; }
.time-col { width: 15%; }
.host-col { width: 12.5%; }
.actions-col { width: 216px; }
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
.center-object-actions { justify-content: space-between; gap: 4px; }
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
.plan-details { display: grid; justify-items: start; gap: 8px; }
.plan-expanded { background: var(--surface-subtle); }
.center-description { margin: 0; color: var(--muted); font-size: var(--workspace-body, 12px); line-height: 20px; overflow-wrap: anywhere; }
.center-object-facts { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 16px; color: var(--muted); font-size: var(--workspace-caption, 11px); overflow-wrap: anywhere; }
.center-more-actions { display: flex; flex-wrap: wrap; gap: 14px; }
.center-feedback { padding: 12px 14px; border: 1px solid var(--border); border-radius: 8px; color: var(--muted); font-size: var(--workspace-body); line-height: 20px; overflow-wrap: anywhere; }
.center-feedback.error { border-color: #f0c2b7; background: var(--coral-soft); color: #ad4935; }
.center-feedback.success { border-color: #c9e2d2; background: var(--brand-soft); color: var(--brand-strong); }
@container (max-width: 1100px) {
  .plans-table :is(th, td) { padding-inline: 8px; }
  .plans-table :is(th, td):first-child { padding-left: 16px; }
  .plans-table :is(th, td):last-child { padding-right: 12px; }
  .actions-col { width: 200px; }
  .trigger-col { width: 14%; }
  .time-col { width: 16%; }
  .host-col { width: 11.5%; }
  .plan-time, .plan-program, .trigger-cell { font-size: 13px; }
}
@container (width < 960px) {
  .center-filter-bar { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .center-filter-bar .filter-actions .button { flex: 1; }
  .plans-table, .plans-table tbody { display: block; }
  .plans-table thead, .plans-table colgroup { display: none; }
  .plans-table tbody tr {
    display: grid; align-items: center; padding: 14px 16px; gap: 6px 16px;
    grid-template-columns: minmax(0, 1fr) 190px 122px 180px;
    grid-template-areas: "name trigger host actions" "program time state actions";
    border-bottom: 1px solid var(--border-soft);
  }
  .plans-table tbody tr:last-child { border-bottom: 0; }
  .plan-scroll .plans-table tbody tr > :is(th, td) { min-width: 0; height: auto; padding: 0; border: 0; }
  .task-name-cell { grid-area: name; }
  .program-cell { grid-area: program; }
  .trigger-cell { grid-area: trigger; }
  .state-cell { grid-area: state; }
  .host-cell { grid-area: host; }
  .actions-cell { grid-area: actions; }
  .plan-time { grid-area: time; color: var(--muted); }
  .plan-time::before { content: '下次执行 '; }
  .plans-table tbody .plan-expanded { grid-template: auto / minmax(0, 1fr); }
}
@container (max-width: 740px) {
  .center-filter-bar { grid-template-columns: repeat(2, minmax(0, 1fr)); padding: 12px 14px 16px; }
  .plans-table tbody tr {
    grid-template-columns: minmax(0, 1fr) minmax(88px, 35%);
    grid-template-areas: "name state" "program program" "trigger host" "time time" "actions actions";
  }
  .plan-name { white-space: normal; overflow-wrap: anywhere; line-height: 1.5; }
  .state-cell, .host-cell { text-align: right; }
  .center-object-actions { justify-content: flex-start; gap: 12px; margin-top: 5px; }
}
@container (max-width: 420px) { .center-filter-bar { grid-template-columns: minmax(0, 1fr); } }
</style>
