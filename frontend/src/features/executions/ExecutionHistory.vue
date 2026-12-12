<script setup>
import { offline } from '../../lib/connection.js'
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
  notificationLabel,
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
function deliveryLabel(item) {
  if (item.kind === 'remote') {
    if (!item.ended_at || item.status === 'success' || item.status === 'cancelled') return '—'
    const labels = { sending: '发送中', historical: '—', unknown: '待确认' }
    if (labels[item.notification_status]) return labels[item.notification_status]
  }
  return notificationLabel(item.notification_status)
}
onBeforeUnmount(suspendExecutionHistory)
</script>

<template>
  <section class="view-stack">
    <section class="panel table-panel" aria-label="任务执行记录">
      <header class="panel-heading">
        <div class="history-heading">
          <p class="history-count" role="status">{{ executionHistoryError ? '记录尚未完整载入' : executionHistoryLoading ? '正在查询记录…' : executionHistoryTotal + ' 条运行记录' }}</p>
          <slot name="scope-help" />
        </div>
        <button
          class="button secondary compact"
          type="button"
          :disabled="offline || executionHistoryLoading"
          @click="loadExecutionHistory()"
        >
          刷新
        </button>
      </header>
      <FilterSection :active="executionFiltersActive">
      <form class="filter-bar execution-filter-bar history-filter-bar" @submit.prevent="!offline && applyExecutionFilters()">
        <label class="filter-field"
          ><span>任务名称</span
          ><input
            v-model="executionFilters.task_name"
            type="search"
            maxlength="100"
            placeholder="输入任务名称"
        /></label>
        <label class="filter-field"
          ><span>运行状态</span
          ><UiSelect v-model="executionFilters.status" label="运行状态" :options="statusOptions" /></label
        >
        <label class="filter-field">
          <span>执行电脑</span>
          <UiSelect v-model="executionFilters.host" label="执行电脑" :options="computers" />
        </label>
        <label class="filter-field"
          ><span>发起人</span
          ><input v-model="executionFilters.requester" type="search" maxlength="100" placeholder="输入发起人"
        /></label>
        <div class="history-date-range">
        <label class="filter-field"
          ><span>开始日期</span><input v-model="executionFilters.date_from" type="date"
        /></label>
        <label class="filter-field"
          ><span>结束日期</span><input v-model="executionFilters.date_to" type="date"
        /></label>
        </div>
        <div class="filter-actions execution-filter-actions">
          <button class="button primary compact" type="submit" :disabled="offline || executionHistoryLoading">
            {{ executionHistoryLoading ? '查询中…' : '查询' }}
          </button>
          <button
            class="button secondary compact"
            type="button"
            :disabled="offline || executionHistoryLoading"
            @click="resetExecutionFilters"
          >
            清空筛选
          </button>
        </div>
      </form>
      </FilterSection>
      <div v-if="executionHistoryError" class="notice warning execution-history-error" role="alert">
        <span>{{ executionHistoryError }}{{ executionHistory.length ? '；下方保留上次载入的记录。' : '' }}</span>
        <button class="text-button" type="button" :disabled="offline || executionHistoryLoading" @click="loadExecutionHistory()">重试读取</button>
      </div>
      <div v-if="executionHistory.length" class="table-wrap">
        <table class="execution-history-table">
          <thead>
            <tr>
              <th>状态</th>
              <th>任务</th>
              <th>执行电脑</th>
              <th>发起人</th>
              <th>触发来源</th>
              <th>提交时间</th>
              <th>完成时间</th>
              <th>耗时</th>
              <th>通知</th>
              <th class="align-right">操作</th>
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
              <td>
                <span class="status-badge"
                  ><i class="status-dot" :class="item.status"></i>{{ programStatusLabel(item.status) }}</span
                >
              </td>
              <td>
                <div class="history-task">
                  <strong :title="item.task_name">{{ item.task_name }}</strong>
                  <small>#{{ item.id }}</small>
                </div>
              </td>
              <td><span class="history-host" :title="computerLabel(item)">{{ computerLabel(item) }}</span></td>
              <td>
                <span v-if="item.requested_by_name !== '—'" class="history-requester">
                  <span class="person-chip" aria-hidden="true">{{ requesterName(item).slice(0, 1) }}</span>
                  <span :title="requesterName(item)">{{ requesterName(item) }}</span>
                </span>
                <span v-else>—</span>
              </td>
              <td>{{ sourceLabel(item.trigger_source) }}</td>
              <td class="history-time">{{ formatTime(item.created_at) }}</td>
              <td class="history-time">{{ formatTime(item.ended_at || item.finished_at || item.completed_at) }}</td>
              <td class="history-duration">{{ formatDuration(item.duration_ms) }}</td>
              <td>{{ deliveryLabel(item) }}</td>
              <td class="align-right">
                <button v-if="canOpen(item)" class="text-button" type="button" @click.stop="showDetail(item)">查看详情</button>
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

        <button class="button secondary" type="button" :disabled="offline" @click="resetExecutionFilters">清空筛选</button>
      </div>
      <div v-else class="empty-state">
        <strong>还没有运行记录</strong>

        <button class="button secondary" type="button" @click="navigateTo('tasks')">打开任务中心</button>
      </div>
      <footer v-if="executionHistoryTotal" class="pagination-bar">
        <span
          >第 {{ executionHistoryStart }}–{{ executionHistoryEnd }} 条，共
          {{ executionHistoryTotal }} 条</span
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
    </section>
    <HostsPage v-if="isAdmin && remoteId" :key="remoteId" drawer-only :open-run-id="remoteId" @close="remoteRun = null" />
  </section>
</template>

<style scoped>
.history-host { display: block; max-width: 9em; overflow: hidden; text-overflow: ellipsis; }
.status-dot.preparing { border-color: var(--blue); background: var(--blue); }
.status-dot.stopping, .status-dot.uncertain { border-color: #a66c12; background: #a66c12; }
.history-count { margin: 0; color: var(--muted); font-size: 12px; }
.view-stack, .table-panel { min-width: 0; max-width: 100%; }
.execution-history-error { margin: 0 18px 16px; flex-wrap: wrap; overflow-wrap: anywhere; }
.execution-history-error > span { min-width: 0; }
.table-wrap { container-type: inline-size; min-width: 0; width: 100%; max-width: 100%; overflow-x: auto; overscroll-behavior-x: contain; }
.execution-history-table { min-width: 990px; table-layout: auto; }
.execution-history-table th, .execution-history-table td { padding-inline: 9px; white-space: nowrap; }
.execution-history-table th { font-size: 12px; font-weight: 500; }
.execution-history-table td { height: 46px; font-size: 13px; }
.history-task, .history-requester { display: inline-flex; align-items: center; gap: 6px; vertical-align: middle; }
.history-task { max-width: clamp(165px, 17vw, 244px); }
.history-task strong, .history-requester > span:last-child { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.history-task strong { color: var(--ink); font-size: 14px; font-weight: 500; }
.history-task small { flex: none; color: var(--muted); font-size: 12px; }
.history-requester { max-width: 8.5em; }
.history-requester .person-chip { flex: none; margin-right: 0; }
.history-time, .history-duration, .history-task small { font-variant-numeric: tabular-nums; }
.history-time { color: var(--muted); }
@container (max-width: 1100px) {
  .execution-history-table th, .execution-history-table td { padding-inline: 8px; }
  .history-task { max-width: 155px; }
  .history-host { max-width: 6em; }
  .history-requester { max-width: 7.5em; }
}
@media (max-width: 720px) { .panel-heading, .pagination-bar { flex-wrap: wrap; } }
</style>
