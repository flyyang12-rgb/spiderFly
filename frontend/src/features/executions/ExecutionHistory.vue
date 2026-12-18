<script setup>
import { offline } from '../../lib/connection.js'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import { compactTime, shanghaiDateKey } from '../../lib/format'
import UiSelect from '../../components/UiSelect.vue'
import { computed, onBeforeUnmount, ref } from 'vue'
import HostsPage from '../hosts/HostsPage.vue'
import { useWorkspaceContext } from '../../workspace/context'
import FilterSection from '../../components/FilterSection.vue'

const {
  applyExecutionFilters,
  executionFilters,
  executionHosts,
  isAdmin,
  executionFiltersActive,
  executionHistory,
  executionHistoryLoading,
  executionHistoryError,
  executionHistoryPage,
  executionHistoryTotal,
  executionHistoryTotalPages,
  formatDuration,
  formatTime,
  goToExecutionPage,
  loadExecutionHistory,
  navigateTo,
  openExecution,
  requesterName,
  resetExecutionFilters,
  sourceLabel,
  programStatusLabel,
  suspendExecutionHistory,
  view,
} = useWorkspaceContext()
const remoteRun = ref(null)
const remoteId = computed(() => {
  const run = remoteRun.value
  return run && executionHosts.value.some(host => host.id === run.host_id) ? run.id : null
})
const statusOptions = [
  { value: 'all', label: '全部状态' },
  { value: 'in_progress', label: '进行中' },
  { value: 'success', label: '成功' },
  { value: 'abnormal', label: '异常' },
  { value: 'cancelled', label: '已取消' },
]
const dateOptions = [
  { value: 'all', label: '全部日期' }, { value: 'today', label: '今天' },
  { value: 'yesterday', label: '昨天' }, { value: 'week', label: '近 7 天' },
  { value: 'custom', label: '自定义' },
]
function query() {
  if (!offline.value && !executionHistoryLoading.value) applyExecutionFilters()
}
function completedAt(item) {
  return item.ended_at || item.finished_at || item.completed_at
}
function triggerText(item) {
  const actor = requesterName(item)
  if (actor === '系统调度' || actor === '—') return sourceLabel(item.trigger_source)
  const trigger = { schedule: '定时', manual: '手动' }[item.trigger_source] || sourceLabel(item.trigger_source)
  return trigger + ' · ' + actor
}
function timeParts(value, submitted) {
  const text = compactTime(value, { showToday: Boolean(submitted) })
  const parts = text.split(' ')
  const clock = parts.pop()
  const sameDay = submitted && shanghaiDateKey(value) === shanghaiDateKey(submitted)
  return { date: sameDay ? '' : parts.join(' '), clock }
}
const rows = computed(() => executionHistory.value.map(item => ({
  item, trigger: triggerText(item), submitted: timeParts(item.created_at),
  ended: timeParts(completedAt(item), item.created_at),
})))
const computers = computed(() => {
  const names = new Map([['主控部署机', 1]])
  for (const host of executionHosts.value) names.set(host.name, (names.get(host.name) || 0) + 1)
  return [
    { value: 'all', label: '全部电脑' }, { value: 'local', label: '主控部署机' },
    ...executionHosts.value.map(host => ({
      value: String(host.id), label: names.get(host.name) > 1 ? host.name + ' #' + host.id : host.name,
    })),
  ]
})
function computerLabel(item) {
  if (item.kind !== 'remote') return '主控部署机'
  return computers.value.find(option => option.value === String(item.host_id))?.label || item.host_name
}
function canOpen(item) { return item.kind !== 'remote' || isAdmin.value }
function showDetail(item) {
  if (!canOpen(item)) return
  if (item.kind === 'remote') remoteRun.value = item
  else openExecution(item)
}
onBeforeUnmount(suspendExecutionHistory)
</script>

<template>
  <section class="history-view" aria-label="任务执行记录" :aria-busy="executionHistoryLoading">
    <Teleport defer :to="view === 'management' ? '#center-tools' : '#workspace-tools'">
      <div class="center-actions">
        <button class="center-icon" type="button" aria-label="刷新" title="刷新运行记录"
          :disabled="offline || executionHistoryLoading" @click="loadExecutionHistory({ reuseFilters: true })">
          <WorkspaceIcon name="refresh" />
        </button>
      </div>
    </Teleport>
    <FilterSection :active="executionFiltersActive">
      <form class="history-filter-bar" @submit.prevent="query">
        <UiSelect v-model="executionFilters.status" label="运行状态" :options="statusOptions" />
        <UiSelect v-model="executionFilters.host" label="执行电脑" :options="computers" />
        <label class="filter-field">
          <input v-model="executionFilters.requester" type="search" maxlength="100" aria-label="发起人" placeholder="发起人" />
        </label>
        <UiSelect v-model="executionFilters.dateRange" label="提交日期" :options="dateOptions" />
        <div v-if="executionFilters.dateRange === 'custom'" class="history-date-range">
          <label class="filter-field">开始日期<input v-model="executionFilters.date_from" type="date" /></label>
          <label class="filter-field">结束日期<input v-model="executionFilters.date_to" type="date" /></label>
        </div>
        <div class="history-search">
          <label class="center-query">
            <WorkspaceIcon name="search" />
            <input v-model="executionFilters.task_name" type="search" maxlength="100" aria-label="搜索任务名称" placeholder="输入任务名称" />
          </label>
          <button class="button primary compact" type="submit" :disabled="offline || executionHistoryLoading">
            {{ executionHistoryLoading ? '查询中…' : '查询' }}
          </button>
          <button class="history-reset" type="button" aria-label="清空筛选" :disabled="offline || executionHistoryLoading" @click="resetExecutionFilters">清空</button>
        </div>
      </form>
    </FilterSection>
    <div class="panel table-panel">
      <div v-if="executionHistoryError" class="notice warning execution-history-error" role="alert">
        <span>{{ executionHistoryError }}{{ executionHistory.length ? '（显示上次结果）' : '' }}</span>
        <button class="text-button" type="button" :disabled="offline || executionHistoryLoading" @click="loadExecutionHistory({ reuseFilters: true })">重试</button>
      </div>
      <div v-if="executionHistory.length" class="table-wrap">
        <table class="execution-history-table">
          <thead>
            <tr>
              <th scope="col">状态</th>
              <th scope="col">任务名称</th>
              <th scope="col">执行电脑</th>
              <th scope="col">触发方式</th>
              <th scope="col" title="按北京时间筛选提交日期">提交时间</th>
              <th scope="col">完成时间</th>
              <th scope="col">耗时</th>
              <th scope="col"><span class="sr-only">详情</span></th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="{ item, trigger, submitted, ended } in rows"
              :key="item.kind + ':' + item.id"
              :class="{ 'clickable-row': canOpen(item) }"
              :tabindex="canOpen(item) ? 0 : undefined"
              @click="showDetail(item)"
              @keydown.enter.self="showDetail(item)"
            >
              <td class="history-state">
                <span class="status-badge" :class="item.status"
                  ><i class="status-dot" :class="item.status"></i>{{ item.status === 'pending' && item.queue_position ? '排队第 ' + item.queue_position + ' 位' : programStatusLabel(item.status) }}</span
                >
              </td>
              <td class="history-name">
                <div class="history-task">
                  <strong :title="item.task_name + ' #' + item.id">{{ item.task_name }}</strong>
                  <small class="sr-only">#{{ item.id }}</small>
                </div>
              </td>
              <td class="history-computer"><span class="history-host" :title="computerLabel(item)">{{ computerLabel(item) }}</span></td>
              <td class="history-source" :title="trigger">{{ trigger }}</td>
              <td class="history-time history-submitted" :title="formatTime(item.created_at)">
                <span v-if="submitted.date" class="history-date">{{ submitted.date }}</span>{{ submitted.clock }}
              </td>
              <td class="history-time history-ended" :class="{ unfinished: !completedAt(item) }" :title="formatTime(completedAt(item))">
                <span v-if="ended.date" class="history-date">{{ ended.date }}</span>{{ ended.clock }}
              </td>
              <td class="history-duration">{{ formatDuration(item.duration_ms, 's') }}</td>
              <td class="history-operation">
                <button v-if="canOpen(item)" class="history-open" type="button" aria-label="查看详情"
                  :title="'查看详情 · ' + item.task_name + ' #' + item.id" @click.stop="showDetail(item)">
                  <svg aria-hidden="true" width="16" height="16" viewBox="0 0 20 20" fill="none">
                    <path d="m7.5 4.5 5.5 5.5-5.5 5.5" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
                  </svg>
                </button>
                <span v-else class="history-limited" title="远程运行日志仅管理员可查看">仅摘要</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-else-if="executionHistoryLoading && !executionHistoryError" class="empty-state compact-empty" role="status">加载中…</div>
      <div v-else-if="!executionHistoryError && executionFiltersActive" class="empty-state compact-empty">
        <strong>没有匹配的运行记录</strong>
      </div>
      <div v-else-if="!executionHistoryError" class="empty-state">
        <strong>暂无运行记录</strong>
        <button class="button secondary" type="button" @click="navigateTo('tasks')">打开 Python 任务</button>
      </div>
      <footer v-if="executionHistoryTotal" class="history-footer">
        <span class="history-count" role="status">共 {{ executionHistoryTotal }} 条</span>
        <div v-if="executionHistoryTotalPages > 1" class="pagination-bar">
          <button
            class="button secondary compact"
            type="button"
            :disabled="offline || (executionHistoryPage <= 1 || executionHistoryLoading)"
            @click="goToExecutionPage(executionHistoryPage - 1)"
          >
            上一页
          </button>
          <strong>{{ executionHistoryPage }} / {{ executionHistoryTotalPages }}</strong>
          <button
            class="button secondary compact"
            type="button"
            :disabled="offline || (executionHistoryPage >= executionHistoryTotalPages || executionHistoryLoading)"
            @click="goToExecutionPage(executionHistoryPage + 1)"
          >
            下一页
          </button>
        </div>
      </footer>
    </div>
    <HostsPage v-if="isAdmin && remoteId" :key="remoteId" drawer-only :open-run-id="remoteId" @close="remoteRun = null" />
  </section>
</template>

<style scoped>
.history-view { min-width: 0; container-type: inline-size; }
.history-view .list-filter-section { margin-bottom: 20px; border: 0; }
.history-filter-bar {
  --field-height: 38px; --workspace-body: 14px;
  display: grid; align-items: center; gap: 10px; min-width: 0;
  grid-template-columns: 116px minmax(116px, 150px) 132px 116px minmax(0, 1fr);
}
.history-search { display: flex; gap: 10px; min-width: 0; justify-content: end; }
.history-search .button { height: 38px; flex: none; }
.history-search .primary { font-weight: 600; }
.history-date-range { grid-column: 1/-1; grid-row: 2; display: flex; flex-wrap: wrap; gap: 12px; font-size: 13px; }
.history-date-range label { display: flex; align-items: center; white-space: nowrap; }
.history-date-range input { min-width: 0; }
.history-reset { flex: none; min-height: 36px; border: 0; padding: 0 5px; background: none; color: var(--muted); cursor: pointer; font-size: 14px; }
.history-reset:hover:not(:disabled) { color: var(--brand-strong); }
.history-reset:disabled { opacity: .55; cursor: default; }
.execution-history-error { margin: 16px 18px; flex-wrap: wrap; overflow-wrap: anywhere; }
.execution-history-error > span { min-width: 0; }
.execution-history-table { table-layout: fixed; }
.execution-history-table :is(th,td) { padding: 0 10px; font-size: 14px; }
.execution-history-table th { height: 46px; background: #f0f4f1; font-size: 13px; font-weight: 500; }
.execution-history-table td { height: clamp(38px, calc(10dvh - 26px - var(--range-space, 0px)), 56px); }
.history-view:has(.history-date-range) { --range-space: 5px; }
@media (min-height: 821px) {
  .execution-history-table td { height: clamp(46px, calc(10dvh - 30px - var(--range-space, 0px)), 56px); }
}
.execution-history-table :is(th,td):first-child { padding-left: 20px; }
th:first-child { width: 118px; }
th:nth-child(3) { width: 13%; }
th:nth-child(4) { width: 14%; }
th:nth-child(5) { width: 176px; }
th:nth-child(6) { width: 128px; }
th:nth-child(7) { width: 80px; }
th:last-child { width: 68px; }
.history-task { min-width: 0; }
.history-task strong, .history-host { display: block; }
.history-task strong, .history-host, .history-source { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.history-task strong { color: var(--ink); font-weight: 500; }
.history-time, .history-duration, .history-footer { font-variant-numeric: tabular-nums; }
.history-time, .history-duration { white-space: nowrap; }
.history-date { color: var(--muted); margin-right: 6px; }
.history-ended .history-date { display: block; }
.history-time:has(.history-date) { line-height: 18px; }
.history-operation { text-align: center; }
.history-open {
  display: inline-grid; place-items: center; width: 32px; height: 32px; padding: 0; border: none;
  border-radius: 7px; background: transparent; color: var(--faint); cursor: pointer; vertical-align: middle;
}
.clickable-row:is(:hover,:focus-within) :is(.history-open, .history-task strong) { color: var(--brand-strong); }
.history-open:is(:hover,:focus-visible) { background: var(--brand-soft); }
.history-limited { color: var(--muted); font-size: 12px; white-space: nowrap; }
.status-badge { color: var(--muted); font-size: 14px; }
.status-badge.success { color: var(--state-success); }
.status-badge:is(.running,.preparing) { color: var(--state-running); }
.status-badge:is(.failed,.timeout) { color: var(--state-failed); }
.status-badge:is(.stopping,.uncertain) { color: var(--state-warning); }
.status-badge .status-dot { border: 0; background: currentColor; opacity: .85; animation: none; }
.history-footer {
  display: flex; align-items: center; flex-wrap: wrap; gap: 6px; padding: 10px 16px 10px 20px;
  min-height: 46px; border-top: 1px solid var(--border-soft); color: var(--muted); font-size: 13px;
}
.history-footer .pagination-bar { margin-left: auto; flex-direction: row; align-items: center; padding: 0; min-height: 0; gap: 10px; border: 0; }
.pagination-bar strong { font-weight: 500; }
@container (max-width: 1120px) {
  .execution-history-table :is(th,td) { padding-inline: 7px; font-size: 13px; }
  .execution-history-table :is(th,td):first-child { padding-left: 14px; }
  th:first-child { width: 104px; }
  th:nth-child(5) { width: 154px; }
  th:nth-child(6) { width: 104px; }
  th:nth-child(7) { width: 70px; }
  th:last-child { width: 56px; }
  .history-task strong { font-size: 14px; }
  .history-footer { padding-inline: 14px; }
}
@container (max-width: 975px) {
  .history-filter-bar { gap: 8px; grid-template-columns: 102px minmax(100px, 130px) 102px 102px minmax(0, 1fr); }
  .history-search { gap: 6px; }
  .history-filter-bar :deep(.ui-select-trigger) { gap: 6px; padding-inline: 9px; }
  .history-task strong { white-space: normal; overflow-wrap: anywhere; line-height: 18px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
  .history-date { display: block; margin: 0; font-size: 12px; }
  th:nth-child(5), th:nth-child(6) { width: 92px; }
  th:nth-child(7) { width: 64px; }
  .status-badge { font-size: 13px; }
}
@container (min-width: 690px) and (max-width: 749px) {
  .history-filter-bar { grid-template-columns: 102px 106px 85px 102px minmax(0,1fr); }
  th:first-child { width: 96px; }
  th:last-child { width: 52px; }
  .history-search :deep(.center-query) { padding-inline: 7px; }
}
@container (max-width: 689px) {
  .history-filter-bar { grid-template-columns: repeat(4, minmax(0,1fr)); }
  .history-search { grid-column: 1/-1; }
  .history-search .center-query { flex: 1; }
  .execution-history-table thead { position: absolute; clip-path: inset(50%); width: 1px; height: 1px; overflow: hidden; }
  .execution-history-table, .execution-history-table tbody { display: block; }
  .execution-history-table tbody tr {
    display: grid; gap: 3px 8px; align-items: center; padding: 12px 14px;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) auto 34px;
    grid-template-areas: "name name state state" "computer source source operation" "submitted ended duration operation";
    border-bottom: 1px solid var(--border-soft);
  }
  .execution-history-table tbody tr:last-child { border: 0; }
  .execution-history-table tbody tr:hover { background: #fafbf9; }
  .history-view .execution-history-table tr td { min-width: 0; padding: 0; height: auto; background: transparent; border: 0; }
  .history-state { grid-area: state; text-align: right; }
  .history-name { grid-area: name; }
  .history-task strong { display: block; }
  .history-computer { grid-area: computer; color: var(--muted); }
  .history-source { grid-area: source; color: var(--muted); }
  .history-submitted { grid-area: submitted; align-self: end; }
  .history-ended { grid-area: ended; align-self: end; }
  .history-view .execution-history-table tr td.history-ended { position: relative; padding-left: 16px; }
  .history-ended:not(.unfinished)::before { position: absolute; left: 0; bottom: 0; content: '→'; margin-right: 6px; color: var(--faint); }
  .history-ended.unfinished { visibility: hidden; }
  .history-duration { grid-area: duration; align-self: end; }
  .history-operation { grid-area: operation; }
  .history-footer .pagination-bar { gap: 6px; }
}
@container (max-width: 600px) {
  .history-filter-bar { grid-template-columns: repeat(2,minmax(0,1fr)); }
  .history-date-range { grid-row: auto; }
  .history-date-range label { width: 100%; }
  .history-view :deep(.list-filter-toggle) { padding: 0; margin-bottom: 8px; }
  .history-view .list-filter-section { margin-bottom: 12px; }
}
@container (max-width: 360px) {
  .history-footer .button.compact { padding-inline: 6px; min-width: 0; }
  .execution-history-table tbody tr { padding-inline: 10px; gap: 4px; }
  .history-view .execution-history-table tr td.history-ended { padding-left: 14px; }
}
</style>
