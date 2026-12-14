<script setup>
import { computed } from 'vue'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import { auditDetail, compactTime } from '../../lib/format'
import { offline } from '../../lib/connection.js'
import { useWorkspaceContext } from '../../workspace/context'
import { useAuditHistory } from './useAuditHistory'

const { auditActionLabel, auditActor, auditTarget, formatTime, me, isAdmin, handleSessionExpired } =
  useWorkspaceContext()
const { items: auditLogs, total, page, totalPages, loading, error, load } =
  useAuditHistory({ me, isAdmin, handleSessionExpired })
const rows = computed(() => auditLogs.value.map(item => ({ item, detail: auditDetail(item) })))
</script>

<template>
  <Teleport to="#center-tools">
    <div class="center-actions audit-tools">
      <button class="center-icon" type="button" aria-label="刷新" title="刷新操作记录"
        :disabled="offline || loading" @click="load()">
        <WorkspaceIcon name="refresh" />
      </button>
    </div>
  </Teleport>
  <section class="panel table-panel audit-panel" aria-labelledby="audit-heading" :aria-busy="loading">
    <h2 class="sr-only" id="audit-heading">操作记录</h2>
    <div v-if="error" class="audit-error" role="alert">{{ error }}{{ auditLogs.length ? '；保留上次记录。' : '' }}<button class="text-button" type="button" :disabled="offline || loading" @click="load()">重试</button></div>
    <div v-if="auditLogs.length" class="table-wrap">
      <table aria-labelledby="audit-heading">
        <thead>
          <tr>
            <th scope="col">时间</th>
            <th scope="col">操作人</th>
            <th scope="col">操作</th>
            <th scope="col">对象</th>
            <th scope="col">说明</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="{ item, detail } in rows" :key="item.id">
            <td class="audit-time" :title="formatTime(item.created_at)">{{ compactTime(item.created_at) }}</td>
            <td class="audit-actor" :title="item.username">{{ auditActor(item) }}</td>
            <td class="audit-action" :title="item.action">{{ auditActionLabel(item.action) }}</td>
            <td class="audit-target" :title="item.target_type">{{ auditTarget(item) }}</td>
            <td class="audit-detail" :title="detail.raw">
              {{ detail.text }}
              <span v-if="detail.status" class="run-badge"
                :class="detail.status === 'timeout' ? 'failed' : detail.status">{{ detail.label }}</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else class="empty-state compact-empty"><strong>{{ loading ? '正在读取操作记录…' : error ? '暂时无法读取记录' : '暂无操作记录' }}</strong></div>
    <footer v-if="total" class="pagination-bar">
      <span role="status">共 {{ total }} 条</span>
      <div>
        <button class="button secondary compact" type="button" :disabled="offline || (loading || page <= 1)" @click="load(page - 1)">上一页</button>
        <strong>{{ page }} / {{ totalPages }}</strong>
        <button class="button secondary compact" type="button" :disabled="offline || (loading || page >= totalPages)" @click="load(page + 1)">下一页</button>
      </div>
    </footer>
  </section>
</template>

<style scoped>
.audit-panel { container-type: inline-size; }
table { table-layout: fixed; font-size: 14px; }
th, td { padding-inline: 20px; }
th { height: 46px; background: #f1f5f2; font-weight: 500; }
th:nth-child(1) { width: 200px; }
th:nth-child(2) { width: 14%; }
th:nth-child(3) { width: 16%; }
th:nth-child(4) { width: 15%; }
td { height: 56px; overflow-wrap: anywhere; line-height: 1.55; }
.audit-time, .pagination-bar { font-variant-numeric: tabular-nums; }
.audit-time, .audit-target { color: var(--muted); }
.audit-action { font-weight: 500; color: var(--ink); }
.audit-detail .run-badge { margin-left: 10px; }
.audit-error { padding: 16px 20px; color: var(--state-failed); overflow-wrap: anywhere; }
.audit-error > button { margin-left: 8px; }
.pagination-bar { padding: 10px 20px; }
.pagination-bar strong { font-weight: 500; }
@container (max-width: 990px) {
  th, td { padding-inline: 12px; }
  th:nth-child(1) { width: 174px; }
  .pagination-bar { padding-inline: 12px; }
}
@container (max-width: 740px) {
  thead { position: absolute; clip-path: inset(50%); width: 1px; height: 1px; overflow: hidden; }
  table, tbody { display: block; }
  tr { display: grid; grid-template-columns: 1fr auto; gap: 4px 10px; padding: 14px 16px; }
  tr + tr { border-top: 1px solid var(--border-soft); }
  td { min-width: 0; height: auto; padding: 0; border: 0; }
  .audit-time { grid-column: 2; grid-row: 1; font-size: 13px; }
  .audit-action { grid-column: 1; grid-row: 1; }
  .audit-detail { grid-column: 1 / -1; grid-row: 2; }
  .audit-actor, .audit-target { color: var(--muted); font-size: 13px; }
  .audit-target { text-align: right; }
  .pagination-bar { flex-flow: row wrap; align-items: center; gap: 8px; padding: 10px 16px; }
  .pagination-bar > div { margin-left: auto; gap: 6px; }
}
@container (max-width: 340px) {
  .pagination-bar { padding-inline: 12px; }
  .pagination-bar .button.compact { padding-inline: 7px; min-width: 0; }
}
</style>
