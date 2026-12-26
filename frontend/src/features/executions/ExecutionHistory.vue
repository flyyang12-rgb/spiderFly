<script setup>
import { offline } from '../../lib/connection.js'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import RunStatusBadge from '../../components/RunStatusBadge.vue'
import { compactTime, formatHistoryDuration, shanghaiDateKey } from '../../lib/format'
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
            <input v-model="executionFilters.task_name" type="search" maxlength="100" aria-label="搜索任务名称" placeholder="搜索任务名称" />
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
              <th scope="col">操作</th>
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
                <RunStatusBadge plain class="status-badge" :status="item.status">
                  {{ item.status === 'pending' && item.queue_position ? '排队第 ' + item.queue_position + ' 位' : programStatusLabel(item.status) }}
                </RunStatusBadge>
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
                <span class="history-caption" aria-hidden="true">提交时间</span>
                <span v-if="submitted.date" class="history-date">{{ submitted.date }}</span>{{ submitted.clock }}
              </td>
              <td class="history-time history-ended" :class="{ unfinished: !completedAt(item) }" :title="formatTime(completedAt(item))">
                <span class="history-caption" aria-hidden="true">完成时间</span>
                <span v-if="ended.date" class="history-date">{{ ended.date }}</span>{{ ended.clock }}
              </td>
              <td class="history-duration" :title="item.duration_ms == null ? undefined : item.duration_ms / 1000 + ' 秒'">
                <span class="history-caption" aria-hidden="true">耗时</span>
                {{ formatHistoryDuration(item.duration_ms) }}
              </td>
              <td class="history-operation">
                <button v-if="canOpen(item)" class="history-open" type="button" aria-label="查看详情"
                  :title="'查看详情 · ' + item.task_name + ' #' + item.id" @click.stop="showDetail(item)">
                  详情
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
.history-view {
  font-family: var(--list-text-font);
  min-width: 0; container-type: inline-size;
}
.history-view .list-filter-section { margin-bottom: 20px; border: 0; }
.history-filter-bar {
  --field-height: 38px; --workspace-body: 14px;
  display: grid; align-items: center; gap: 10px; min-width: 0;
  grid-template-columns: 116px minmax(116px, 150px) 132px 116px minmax(0, 1fr);
}
.history-search { display: flex; gap: 10px; min-width: 0; justify-content: end; }
.history-search .button { height: 38px; flex: none; }
.history-search .primary { --action-green: #008c3a; font-weight: 600; padding-inline: 18px; background: var(--action-green); }
.history-date-range { grid-column: 1/-1; grid-row: 2; display: flex; flex-wrap: wrap; gap: 12px; font-size: 13px; }
.history-date-range label { display: flex; align-items: center; white-space: nowrap; }
.history-date-range input { min-width: 0; }
.history-reset { flex: none; min-height: 36px; border: 0; padding: 0 5px; background: none; color: #53655c; cursor: pointer; font-size: 14px; }
.history-reset:hover:not(:disabled) { color: var(--brand-strong); }
.history-reset:disabled { opacity: .55; cursor: default; }
.execution-history-error { margin: 16px 18px; flex-wrap: wrap; overflow-wrap: anywhere; }
.execution-history-error > span { min-width: 0; }
.execution-history-table { table-layout: fixed; }
.execution-history-table :is(th,td) { padding: 0 10px; font-size: 14px; }
.execution-history-table th { height: 46px; background: #f0f4f1; color: #485c51; font-size: 13px; font-weight: 500; }
.execution-history-table td { height: clamp(38px, calc(10dvh - 30px - var(--range-space, 0px)), 56px); }
.history-view:has(.history-date-range) { --range-space: 5px; }
.execution-history-table :is(th,td):first-child { padding-left: 20px; }
th:first-child { width: 138px; }
th:nth-child(3), th:nth-child(4), th:nth-child(5) { width: 13%; }
th:nth-child(6) { width: 12%; }
th:nth-child(7) { width: 10%; }
th:last-child { width: 90px; text-align: center; }
.history-task { min-width: 0; }
.history-task strong, .history-host { display: block; }
.history-task strong, .history-host, .history-source { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.history-task strong { color: var(--ink); font-size: 15px; font-weight: 500; }
.history-source, .history-host { color: var(--muted); }
.history-time, .history-duration, .history-footer {
  font-family: var(--list-data-font);
  font-variant-numeric: tabular-nums;
}
.execution-history-table :is(.history-time,.history-duration) { font-size: 15px; white-space: nowrap; color: #526359; }
.history-ended:not(.unfinished) { color: var(--ink); font-weight: 600; }
.history-ended.unfinished, .history-ended.unfinished + .history-duration { color: #88958c; }
.history-caption { display: none; }
.history-date { display: block; font-size: 12px; color: var(--muted); font-weight: 400; }
.history-time:has(.history-date) { line-height: 18px; }
.history-operation { text-align: center; }
.history-open {
  height: 32px; min-width: 44px; padding: 0 7px; font-size: 13px; white-space: nowrap; color: #38634c;
  cursor: pointer; border: 0; border-radius: 7px; background: transparent; vertical-align: middle;
}
.clickable-row:is(:hover,:focus-within) .history-task strong { color: var(--brand-strong); }
.history-open:is(:hover,:focus-visible) { background: var(--brand-soft); }
.history-limited { color: var(--muted); font-size: 12px; white-space: nowrap; }
.history-footer {
  display: flex; align-items: center; flex-wrap: wrap; gap: 6px; padding: 10px 16px 10px 20px;
  min-height: 46px; border-top: 1px solid var(--border-soft); color: var(--muted); font-size: 13px;
}
.history-footer .pagination-bar { margin-left: auto; flex-direction: row; align-items: center; padding: 0; min-height: 0; gap: 10px; border: 0; }
.pagination-bar strong { font-weight: 500; }
@container (min-width: 976px) {
  .history-open, .history-state .status-badge { font-size: 14px; }
}
@media (min-width: 901px) and (max-height: 890px) {
  .history-view .list-filter-section { margin-bottom: 10px; }
  .history-footer { padding-block: 6px; }
}
@container (max-width: 1120px) {
  .execution-history-table :is(th,td) { padding-inline: 7px; font-size: 13px; }
  .execution-history-table :is(th,td):first-child { padding-left: 14px; }
  .history-footer { padding-inline: 14px; }
}
@container (max-width: 975px) {
  .execution-history-table :is(.history-time,.history-duration) { font-size: 14px; }
  .history-filter-bar { gap: 8px; grid-template-columns: 102px minmax(100px, 130px) 102px 102px minmax(0, 1fr); }
  .history-search { gap: 6px; }
  .history-filter-bar :deep(.ui-select-trigger) { gap: 6px; padding-inline: 9px; }
  .history-task strong { font-size: 14px; white-space: normal; text-wrap: balance; overflow-wrap: anywhere; line-height: 18px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
  .history-state .status-badge { font-size: 13px; gap: 4px; }
  .execution-history-table :is(th,td) { padding-inline: 5px; }
  .execution-history-table :is(th,td):first-child { padding-left: 10px; }
  th:first-child { width: 120px; }
  th:nth-child(5), th:nth-child(6) { width: 83px; }
  th:nth-child(7) { width: 78px; }
  th:last-child { width: 60px; }
}
@container (min-width: 690px) and (max-width: 749px) {
  .history-filter-bar { grid-template-columns: 102px 106px 85px 102px minmax(0,1fr); }
  .history-search :deep(.center-query) { padding-inline: 7px; }
}
@container (max-width: 689px) {
  .history-filter-bar { grid-template-columns: repeat(4, minmax(0,1fr)); }
  .history-search { grid-column: 1/-1; }
  .history-search .center-query { flex: 1; }
  .execution-history-table thead { position: absolute; clip-path: inset(50%); width: 1px; height: 1px; overflow: hidden; }
  .execution-history-table, .execution-history-table tbody { display: block; }
  .execution-history-table tbody tr {
    display: grid; gap: 2px 8px; align-items: center; padding: 13px 14px;
    grid-template-columns: repeat(2, minmax(0, 1fr)) minmax(88px, max-content);
    grid-template-areas: "name name state" "computer source operation" "submitted ended duration";
    border-bottom: 1px solid var(--border-soft);
  }
  .execution-history-table tbody tr:last-child { border: 0; }
  .history-view .execution-history-table tr td { min-width: 0; padding: 0; height: auto; background: transparent; border: 0; }
  .history-state { grid-area: state; justify-self: end; }
  .history-name { grid-area: name; }
  .history-task strong { display: block; font-weight: 600; }
  .history-computer { grid-area: computer; }
  .history-source { grid-area: source; }
  .history-caption { display: block; color: var(--muted); font-size: 12px; font-weight: 400; line-height: 18px; }
  .history-submitted { grid-area: submitted; }
  .history-ended { grid-area: ended; }
  .history-duration { grid-area: duration; text-align: right; }
  .history-time, .history-duration {
    display: flex; flex-direction: column; justify-content: space-between; align-self: stretch; line-height: 18px;
  }
  .history-operation { grid-area: operation; text-align: right; }
  .history-open { padding: 0; text-align: right; }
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
  .history-host { font-size: 12px; }
}
</style>
