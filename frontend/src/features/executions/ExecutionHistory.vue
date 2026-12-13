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
  executionHistoryEnd,
  executionHistoryLoading,
  executionHistoryError,
  executionHistoryPage,
  executionHistoryStart,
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
const dayMs = 86400000
function currentRange() {
  const { date_from: from, date_to: to } = executionFilters
  if (!from && !to) return 'all'
  const now = Date.now()
  if (from === to && from === shanghaiDateKey(now)) return 'today'
  if (from === to && from === shanghaiDateKey(now - dayMs)) return 'yesterday'
  if (from === shanghaiDateKey(now - 6 * dayMs) && to === shanghaiDateKey(now)) return 'week'
  return 'custom'
}
const dateRange = ref(currentRange())
function setRange(value) {
  dateRange.value = value
  if (value === 'custom') return
  const now = Date.now()
  const start = { today: 0, yesterday: 1, week: 6 }[value]
  executionFilters.date_from = value === 'all' ? '' : shanghaiDateKey(now - start * dayMs)
  executionFilters.date_to = value === 'all' ? '' : shanghaiDateKey(now - (value === 'yesterday' ? dayMs : 0))
}
function query() {
  if (offline.value || executionHistoryLoading.value) return
  setRange(dateRange.value)
  applyExecutionFilters()
}
function clearFilters() {
  dateRange.value = 'all'
  resetExecutionFilters()
}
function completedAt(item) {
  return item.ended_at || item.finished_at || item.completed_at
}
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
  <section class="history-view" aria-label="任务执行记录">
    <Teleport to="#center-tools">
      <div class="center-actions">
        <button class="center-icon" type="button" aria-label="刷新" title="刷新运行记录"
          :disabled="offline || executionHistoryLoading" @click="loadExecutionHistory({ reuseFilters: true })">
          <WorkspaceIcon name="refresh" />
        </button>
        <button class="button secondary compact" type="button" :disabled="offline || executionHistoryLoading" @click="clearFilters">清空筛选</button>
      </div>
    </Teleport>
    <FilterSection :active="executionFiltersActive">
      <form class="history-filter-bar" @submit.prevent="query">
        <UiSelect v-model="executionFilters.status" label="运行状态" :options="statusOptions" />
        <UiSelect v-model="executionFilters.host" label="执行电脑" :options="computers" />
        <label class="filter-field">
          <input v-model="executionFilters.requester" type="search" maxlength="100" aria-label="发起人" placeholder="输入发起人" />
        </label>
        <UiSelect :model-value="dateRange" label="提交日期" :options="dateOptions" @update:model-value="setRange" />
        <div v-if="dateRange === 'custom'" class="history-date-range">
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
        </div>
      </form>
    </FilterSection>
    <div class="panel table-panel">
      <div v-if="executionHistoryError" class="notice warning execution-history-error" role="alert">
        <span>{{ executionHistoryError }}{{ executionHistory.length ? '；下方保留上次载入的记录。' : '' }}</span>
        <button class="text-button" type="button" :disabled="offline || executionHistoryLoading" @click="loadExecutionHistory({ reuseFilters: true })">重试读取</button>
      </div>
      <div v-if="executionHistory.length" class="table-wrap">
        <table class="execution-history-table">
          <thead>
            <tr>
              <th>状态</th>
              <th>任务名称</th>
              <th>执行电脑</th>
              <th>发起人</th>
              <th><span class="wide-label">触发方式</span><span class="compact-label">触发 / 发起人</span></th>
              <th title="进行中的记录优先，其次是排队和已结束的记录">提交时间</th>
              <th>完成时间</th>
              <th>耗时</th>
              <th class="history-operation">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="item in executionHistory"
              :key="item.kind + ':' + item.id"
              :class="{ 'clickable-row': canOpen(item) }"
              :tabindex="canOpen(item) ? 0 : undefined"
              @click="showDetail(item)"
              @keydown.enter.self="showDetail(item)"
            >
              <td class="history-state">
                <span class="status-badge" :class="item.status"
                  ><i class="status-dot" :class="item.status"></i>{{ programStatusLabel(item.status) }}</span
                >
              </td>
              <td class="history-name">
                <div class="history-task">
                  <strong :title="item.task_name + ' #' + item.id">{{ item.task_name }}</strong>
                  <small class="sr-only">#{{ item.id }}</small>
                </div>
              </td>
              <td class="history-computer"><span class="history-host" :title="computerLabel(item)">{{ computerLabel(item) }}</span></td>
              <td class="history-user">
                <span v-if="item.requested_by_name !== '—'" class="history-requester">
                  <span :title="requesterName(item)">{{ requesterName(item) }}</span>
                </span>
                <span v-else>—</span>
              </td>
              <td class="history-source">{{ sourceLabel(item.trigger_source) }}</td>
              <td class="history-time history-submitted" :title="formatTime(item.created_at)">{{ compactTime(item.created_at, { showToday: false }) }}</td>
              <td class="history-time history-ended" :class="{ unfinished: !completedAt(item) }" :title="formatTime(completedAt(item))">{{ compactTime(completedAt(item), { showToday: false }) }}</td>
              <td class="history-duration">{{ formatDuration(item.duration_ms, 's') }}</td>
              <td class="history-operation">
                <button v-if="canOpen(item)" class="row-action" type="button" @click.stop="showDetail(item)">查看详情</button>
                <span v-else class="history-time" title="远程运行日志仅管理员可查看">仅摘要</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-else-if="executionHistoryLoading" class="empty-state compact-empty">
        <strong>正在读取运行记录…</strong>
      </div>
      <div v-else-if="executionHistoryError" class="empty-state compact-empty">
        <strong>暂时无法读取运行记录</strong>

      </div>
      <div v-else-if="executionFiltersActive" class="empty-state compact-empty">
        <strong>没有匹配的运行记录</strong>

        <button class="button secondary" type="button" :disabled="offline" @click="clearFilters">重置筛选</button>
      </div>
      <div v-else class="empty-state">
        <strong>还没有运行记录</strong>

        <button class="button secondary" type="button" @click="navigateTo('tasks')">打开任务中心</button>
      </div>
      <footer v-if="executionHistoryTotal" class="pagination-bar">
        <span
          >第 {{ executionHistoryStart }}–{{ executionHistoryEnd }} 条</span
        >
        <div>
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
    <div class="history-heading">
      <p class="history-count" role="status">{{ executionHistoryError ? '记录尚未完整载入' : executionHistoryLoading ? '正在查询记录…' : executionHistoryTotal + ' 条运行记录' }}</p>
      <slot name="scope-help" />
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
.history-search .button { height: 38px; font-weight: 600; }
.history-date-range { grid-column: 1/-1; grid-row: 2; display: flex; flex-wrap: wrap; gap: 12px; font-size: 13px; }
.history-date-range label { display: flex; align-items: center; white-space: nowrap; }
.history-date-range input { min-width: 0; }
.history-count { margin: 0; color: var(--muted); font-size: 12px; }
.history-heading { margin-top: 12px; }
.execution-history-error { margin: 16px 18px; flex-wrap: wrap; overflow-wrap: anywhere; }
.execution-history-error > span { min-width: 0; }
.table-wrap { min-width: 0; width: 100%; max-width: 100%; overflow-x: auto; overscroll-behavior-x: contain; }
.execution-history-table td.history-time { white-space: normal; min-width: 94px; word-break: keep-all; }
.execution-history-table th, .execution-history-table td { padding-inline: 10px; white-space: nowrap; }
.execution-history-table th { height: 47px; font-size: 13px; font-weight: 500; background: #f0f4f1; }
.execution-history-table td { height: 69px; font-size: 14px; }
.execution-history-table :is(th,td):first-child { padding-left: 22px; }
.execution-history-table :is(th,td):last-child { padding-right: 22px; }
.history-operation { width: 1%; text-align: center; }
.history-operation .row-action { padding-inline: 14px; }
.history-task { position: relative; min-width: 128px; }
.history-task strong, .history-host, .history-requester { display: block; overflow: hidden; text-overflow: ellipsis; }
.history-task strong { color: var(--ink); font-size: 15px; font-weight: 500; max-width: clamp(148px, 17cqw, 240px); }
.history-host { max-width: 9em; }
.history-requester { max-width: 6em; }
.execution-history-table .history-time, .history-duration { font-size: 13px; font-variant-numeric: tabular-nums; }
.execution-history-table .history-duration { min-width: 76px; white-space: nowrap; }
.status-badge { color: var(--muted); font-size: 14px; }
.status-badge.success { color: var(--state-success); }
.status-badge:is(.running,.preparing,.pending) { color: var(--state-running); }
.status-badge:is(.failed,.timeout) { color: var(--state-failed); }
.status-badge:is(.stopping,.uncertain) { color: var(--state-warning); }
.status-badge .status-dot { border: 0; background: currentColor; opacity: .85; animation: none; }
@container (max-width: 1120px) {
  .execution-history-table :is(th,td) { padding-inline: 7px; font-size: 13px; }
  .execution-history-table :is(th,td):first-child { padding-left: 14px; }
  .execution-history-table :is(th,td):last-child { padding-right: 14px; }
  .history-host { max-width: 6em; }
  .history-task strong { max-width: 150px; font-size: 14px; }
  .history-requester { max-width: 5em; }
}
.compact-label { display: none; }
@container (max-width: 1000px) {
  .compact-label { display: inline; font-size: 12px; }
  .wide-label { display: none; }
  .execution-history-table, .execution-history-table :is(thead,tbody) { display: block; }
  .execution-history-table tr {
    display: grid; align-items: center; gap: 2px 12px; padding: 11px 14px;
    grid-template-columns: 84px minmax(0,1.6fr) minmax(0,1fr) 78px 110px 76px 82px;
    grid-template-areas: "state name computer source submitted duration operation"
                         "state name computer user ended duration operation";
    border-bottom: 1px solid var(--border-soft);
  }
  .execution-history-table thead tr {
    grid-template-areas: "state name computer source submitted duration operation";
    min-height: 47px; background: #f0f4f1;
  }
  .execution-history-table th:nth-child(4), .execution-history-table th:nth-child(7) { display: none; }
  .execution-history-table tbody tr:last-child { border-bottom: 0; }
  .execution-history-table tbody tr:hover { background: #fafbf9; }
  .history-view .execution-history-table tr :is(th,td) {
    min-width: 0; height: auto; padding: 0; border: 0; width: auto; background: transparent;
  }
  .history-state { grid-area: state; }
  .history-name { grid-area: name; }
  .history-computer { grid-area: computer; }
  .history-user { grid-area: user; color: var(--muted); }
  .history-source { grid-area: source; }
  .history-submitted { grid-area: submitted; }
  .history-ended { grid-area: ended; color: var(--muted); }
  .history-duration { grid-area: duration; }
  .history-operation { grid-area: operation; }
  .history-task { min-width: 0; }
  .history-task strong, .history-host, .history-requester { max-width: 100%; }
  .execution-history-table .history-ended, .execution-history-table .history-user { font-size: 12px; }
  .history-ended::before { content: '完成 '; }
  .history-ended.unfinished { visibility: hidden; }
  .execution-history-table .history-time { overflow-wrap: anywhere; }
}
@container (max-width: 720px) {
  .execution-history-table thead { display: none; }
  .execution-history-table tbody tr {
    padding-block: 15px; gap: 5px 12px; grid-template-columns: minmax(0,1fr) auto;
    grid-template-areas: "name state" "computer duration" "source user" "submitted operation" "ended operation";
  }
  .history-duration::before { content: '耗时 '; color: var(--muted); }
  .history-submitted::before { content: '提交 '; color: var(--muted); }
  .history-state, .history-user, .history-duration { text-align: right; }
  .history-requester { max-width: 7em; }
  .history-time { color: var(--muted); }
  .history-task strong { white-space: normal; overflow-wrap: anywhere; }
  .history-operation .row-action { width: 100%; }
}
@container (max-width: 850px) {
  .history-filter-bar { grid-template-columns: repeat(4,minmax(0,1fr)); }
  .history-search { grid-column: 1/-1; }
  .history-search .center-query { flex: 1; }
}
@container (max-width: 600px) {
  .history-filter-bar { grid-template-columns: repeat(2,minmax(0,1fr)); }
  .history-date-range { grid-row: auto; }
  .history-date-range label { width: 100%; }
  .pagination-bar { flex-wrap: wrap; }
}
</style>
