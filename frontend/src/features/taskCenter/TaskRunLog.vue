<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { request } from '../../lib/api'
import { offline } from '../../lib/connection'
import { useWorkspaceContext } from '../../workspace/context'
import { compactTime, formatTime, runCaption } from '../../lib/format'
import RunLog from '../hosts/RunLog.vue'
import { localErrorLog, remoteLogBlocks, missingReason } from '../executions/runLog.js'

const props = defineProps({ run: { type: Object, required: true } })
const { handleSessionExpired, isAdmin } = useWorkspaceContext()
const remote = props.run.kind === 'remote'
const emit = defineEmits(['visible-reason'])
const detail = ref(null)
const log = ref(null)
const error = ref('')
const loading = ref(false)
let controller

const blocks = computed(() => remoteLogBlocks(detail.value?.events))
const errorLog = computed(() => {
  const run = detail.value
  if (!remote) return localErrorLog(run)
  return run.status === 'succeeded' ? '' : missingReason(run.error, blocks.value)
})
// The drawer may repeat this run's reason above the log. Keep that fallback
// until the full log is loaded, and restore it if a refresh fails.
watch([detail, error], ([run, failure]) => {
  const reason = remote ? run?.error : run?.error_message
  emit('visible-reason', (failure || run?.status === 'succeeded') ? '' : (reason || ''))
})

// Wait for the parent to remove its duplicate reason before positioning the log.
// Later refreshes must leave the reader's scroll position alone.
watch([detail, error], async () => {
  await nextTick()
  const block = log.value
  if (!block) return
  const target = block.querySelector('.log-error, [role="alert"]') || block
  target.scrollIntoView({ block: 'nearest' })
}, { once: true })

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
  <section ref="log" class="task-log" aria-label="运行日志" :aria-busy="loading">
    <div class="log-caption">
      <strong :title="remote ? 'Agent' : '主控'">{{ runCaption(run) }}</strong>
      <span v-if="run.ended_at" :title="formatTime(run.ended_at)">结束 {{ compactTime(run.ended_at, { showToday:false }) }}</span>
      <button v-if="error || !run.ended_at" class="text-button" type="button" :disabled="offline || loading" @click="load">
        {{ error ? '重试' : '刷新日志' }}
      </button>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else-if="!detail" role="status">{{ offline ? '连接恢复后读取日志' : '正在读取日志…' }}</p>
    <template v-else-if="remote">
      <p v-if="detail.events_truncated">仅显示最近 500 条事件</p>
      <RunLog v-if="blocks.length || !errorLog" :blocks="blocks" />
      <pre v-if="errorLog" class="log-error" tabindex="0">{{ errorLog }}</pre>
    </template>
    <template v-else>
      <pre v-if="detail.stdout" tabindex="0">{{ detail.stdout }}</pre>
      <pre v-if="errorLog" class="log-error" tabindex="0">{{ errorLog }}</pre>
      <p v-if="!detail.stdout && !detail.stderr && !detail.error_message">{{ run.ended_at ? '暂无日志' : '等待日志…' }}</p>
    </template>
  </section>
</template>

<style scoped>
.task-log {
  --host-border: transparent; --host-soft: var(--log-background); --host-text: var(--log-foreground); --host-muted: var(--muted);
  --host-log-error: var(--log-error);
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
.task-log :is(.log-error, [role="alert"]) { scroll-margin-block: 12px; }
.task-log p[role="alert"] { color: #a53721; }
</style>
