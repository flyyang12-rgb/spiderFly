<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { request } from '../../lib/api'
import { offline } from '../../lib/connection'
import { useWorkspaceContext } from '../../workspace/context'
import RunLog from '../hosts/RunLog.vue'
import { localErrorLog, remoteLogBlocks, missingReason } from '../executions/runLog.js'

const props = defineProps({ run: { type: Object, required: true } })
const { handleSessionExpired, isAdmin } = useWorkspaceContext()
const remote = props.run.kind === 'remote'
const emit = defineEmits(['visible-reason', 'load-error'])
const detail = ref(null)
const log = ref(null)
const error = ref('')
const loading = ref(false)
let controller
let requestSeq = 0

const blocks = computed(() => remoteLogBlocks(detail.value?.events))
const errorLog = computed(() => {
  const run = detail.value
  if (!run) return ''
  if (!remote) return localErrorLog(run)
  return run.status === 'succeeded' ? '' : missingReason(run.error, blocks.value)
})
const hasLocalText = computed(() => Boolean(detail.value?.stdout || errorLog.value))

// The drawer may repeat this run's reason above the log. Keep that fallback
// until the full log is loaded, and restore it if a refresh fails.
watch([detail, error], ([run, failure]) => {
  const reason = remote ? run?.error : run?.error_message
  emit('visible-reason', (failure || run?.status === 'succeeded') ? '' : (reason || ''))
})
watch(error, value => emit('load-error', Boolean(value)), { immediate: true })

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
  if (offline.value || (remote && !isAdmin.value)) return
  controller?.abort()
  const activeController = controller = new AbortController()
  const { signal } = activeController
  const seq = ++requestSeq
  loading.value = true
  error.value = ''
  try {
    const result = await request((remote ? '/remote-runs/' : '/executions/') + props.run.id, { signal })
    if (signal.aborted || seq !== requestSeq) return
    detail.value = result
  } catch (failure) {
    if (signal.aborted || seq !== requestSeq) return
    if (failure.status === 401) handleSessionExpired()
    else error.value = failure.message || '日志读取失败'
  } finally {
    if (seq === requestSeq && controller === activeController) {
      controller = null
      loading.value = false
    }
  }
}

watch([offline, () => props.run.status], load, { immediate: true })
onBeforeUnmount(() => {
  requestSeq++
  controller?.abort()
})
</script>

<template>
  <section ref="log" class="task-log" aria-label="运行日志" :aria-busy="loading">
    <p v-if="error" class="log-alert" role="alert">
      <span>{{ error }}</span>
      <button type="button" class="plain" :disabled="offline || loading" @click="load">重试</button>
    </p>
    <div v-else class="log-terminal" tabindex="0">
      <pre v-if="!detail" class="log-muted">{{ offline ? '连接恢复后读取日志' : '正在读取…' }}</pre>
      <template v-else-if="remote">
        <RunLog v-if="blocks.length" :blocks="blocks" />
        <pre v-if="errorLog" class="log-error">{{ errorLog }}</pre>
        <pre v-if="!blocks.length && !errorLog" class="log-muted">{{ run.ended_at ? '暂无详细日志' : '等待日志…' }}</pre>
      </template>
      <template v-else>
        <pre v-if="detail.stdout">{{ detail.stdout }}</pre>
        <pre v-if="errorLog" class="log-error">{{ errorLog }}</pre>
        <pre v-if="!hasLocalText" class="log-muted">{{ run.ended_at ? '暂无详细日志' : '等待日志…' }}</pre>
      </template>
    </div>
    <div v-if="!error && (!run.ended_at || detail?.events_truncated)" class="log-foot">
      <span v-if="detail?.events_truncated">仅显示最近 500 条事件</span>
      <button v-if="!run.ended_at" type="button" class="plain" :disabled="offline || loading" @click="load">刷新日志</button>
    </div>
  </section>
</template>

<style scoped>
.task-log { margin-top: 10px; min-width: 0; }
.log-terminal {
  --host-border: transparent; --host-soft: transparent; --host-text: #eff9f1;
  --host-log-error: #ffb4a6;
  max-height: 280px; padding: 14px; overflow: auto; overscroll-behavior: contain;
  border-radius: 9px; background: #17231c; color: #eff9f1; color-scheme: dark;
}
.log-terminal pre {
  margin: 0; padding: 0; border: 0; background: transparent; color: inherit;
  font: 13px/1.7 Consolas, "SFMono-Regular", monospace;
  white-space: pre-wrap; word-break: break-word;
}
.log-terminal pre + pre { margin-top: 8px; }
.log-terminal .log-error { color: #ffb4a6; }
.log-terminal .log-muted { color: #9eb5a6; }
.log-terminal :deep(.run-log) { max-height: none; padding: 0; border: 0; border-radius: 0; background: transparent; overflow: visible; }
.log-terminal :deep(.run-log pre) { font: 13px/1.7 Consolas, "SFMono-Regular", monospace; color: #eff9f1; }
.log-terminal :deep(.run-log .log-error) { color: #ffb4a6; }
.log-terminal :deep(.log-empty) { margin: 0; color: #9eb5a6; font-size: 13px; }
.log-alert {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  margin: 0; padding: 10px 12px; border-radius: 8px; background: #fff4f0; color: #a53721; font-size: 13px;
}
.log-foot { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-top: 6px; font-size: 12.5px; color: var(--muted); }
.plain { border: 0; background: none; padding: 2px; color: var(--brand-strong); font: inherit; font-size: 13px; cursor: pointer; }
.plain:hover:not(:disabled) { text-decoration: underline; text-underline-offset: 3px; }
.plain:disabled { opacity: 0.5; cursor: default; }
</style>
