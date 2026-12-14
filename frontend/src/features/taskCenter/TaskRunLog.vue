<script setup>
import { onBeforeUnmount, ref, watch } from 'vue'
import { request } from '../../lib/api'
import { offline } from '../../lib/connection'
import { useWorkspaceContext } from '../../workspace/context'
import { formatTime } from '../../lib/format'
import RunLog from '../hosts/RunLog.vue'

const props = defineProps({ run: { type: Object, required: true } })
const { handleSessionExpired, isAdmin } = useWorkspaceContext()
const remote = props.run.kind === 'remote'
const detail = ref(null)
const error = ref('')
const loading = ref(false)
let controller

async function load() {
  if (offline.value || loading.value || (remote && !isAdmin.value)) return
  controller = new AbortController()
  const { signal } = controller
  loading.value = true
  error.value = ''
  try {
    const result = await request((remote ? '/remote-runs/' : '/executions/') + props.run.id, { signal })
    if (!signal.aborted) detail.value = result
  } catch (failure) {
    if (signal.aborted) return
    if (failure.status === 401) handleSessionExpired()
    else error.value = failure.message || '日志读取失败'
  } finally {
    if (!signal.aborted) loading.value = false
  }
}

watch([offline, () => props.run.status], load, { immediate: true })
onBeforeUnmount(() => controller?.abort())
</script>

<template>
  <section class="task-log" aria-label="运行日志" :aria-busy="loading">
    <div class="log-caption">
      <strong>{{ remote ? 'Agent' : '主控' }} #{{ run.id }} · {{ run.host_name }}</strong>
      <span v-if="run.ended_at">结束 {{ formatTime(run.ended_at) }}</span>
      <button v-if="error || !run.ended_at" class="text-button" type="button" :disabled="offline || loading" @click="load">
        {{ error ? '重试' : '刷新日志' }}
      </button>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else-if="!detail" role="status">{{ offline ? '连接恢复后读取日志' : '正在读取日志…' }}</p>
    <template v-else-if="remote">
      <p v-if="detail.events_truncated">仅显示最近 500 条事件</p>
      <RunLog :events="detail.events" />
      <pre v-if="detail.error && detail.status !== 'succeeded'" class="log-error" tabindex="0">{{ detail.error }}</pre>
    </template>
    <template v-else>
      <pre v-if="detail.stdout" tabindex="0">{{ detail.stdout }}</pre>
      <pre v-if="detail.stderr || detail.error_message" class="log-error" tabindex="0">{{ detail.stderr || detail.error_message }}</pre>
      <p v-if="!detail.stdout && !detail.stderr && !detail.error_message">{{ run.ended_at ? '暂无日志' : '等待日志…' }}</p>
    </template>
  </section>
</template>

<style scoped>
.task-log {
  --host-border: transparent; --host-soft: #17231c; --host-text: #eff9f1; --host-muted: var(--muted);
  --host-log-error: #ffb59c;
  --control-focus: var(--brand); display: grid; grid-template-columns: minmax(0, 1fr); gap: 8px; padding: 12px;
  background: var(--surface-subtle); overflow-wrap: anywhere; font-size: 13px;
}
.log-caption { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 16px; color: var(--muted); }
.log-caption strong { font-weight: 500; color: var(--ink); }
.log-caption button { margin-left: auto; }
.task-log p { margin: 0; color: var(--muted); }
.task-log > pre, .task-log :deep(.run-log) { margin: 0; max-height: 300px; padding: 12px; overflow: auto; overscroll-behavior: contain;
  border: 0; border-radius: 8px; background: var(--host-soft); color: var(--host-text); color-scheme: dark;
  white-space: pre-wrap; overflow-wrap: anywhere; }
.task-log > .log-error { color: var(--host-log-error); }
.task-log p[role="alert"] { color: #a53721; }
</style>
