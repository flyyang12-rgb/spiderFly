<script setup>
import { offline } from '../../lib/connection.js'
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { programStatusLabel, sourceLabel } from '../../lib/format'
import { request } from '../../lib/api'
import { useWorkspaceContext } from '../../workspace/context'

const props = defineProps({ program: { type: Object, required: true } })
const emit = defineEmits(['close'])
const { formatTime, formatDuration, handleSessionExpired } = useWorkspaceContext()
const dialog = ref(null)
const items = ref([])
const expanded = ref(null)
const successes = ref(0)
const singleDay = computed(() => props.program.dateFrom === props.program.dateTo)
const scope = computed(() => singleDay.value ? props.program.dateFrom : props.program.dateFrom + ' 至 ' + props.program.dateTo)
const page = ref(1)
const total = ref(0)
const totalPages = ref(1)
const loading = ref(true)
const error = ref('')
const closing = ref(false)
let controller
let previousFocus
let previousOverflow
let closeTimer

function requestClose() {
  if (closing.value) return
  controller?.abort()
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    emit('close')
    return
  }
  closing.value = true
  closeTimer = window.setTimeout(() => emit('close'), 180)
}

async function load(targetPage = 1) {
  controller?.abort()
  const current = new AbortController()
  controller = current
  loading.value = true
  error.value = ''
  const params = new URLSearchParams({ program_key: props.program.key,
    date_from: props.program.dateFrom, date_to: props.program.dateTo,
    page: String(targetPage), page_size: '10' })
  try {
    const result = await request('/overview/program-history?' + params, { signal: current.signal })
    if (current.signal.aborted) return
    items.value = result.items
    successes.value = result.successes
    expanded.value = null
    dialog.value?.querySelector('.program-history-body')?.scrollTo(0, 0)
    page.value = result.page
    total.value = result.total
    totalPages.value = result.total_pages
  } catch (failure) {
    if (current.signal.aborted) return
    if (failure.status === 401) handleSessionExpired()
    else error.value = failure.message || '运行记录读取失败'
  } finally {
    if (!current.signal.aborted) {
      loading.value = false
      await nextTick()
      if (dialog.value?.open && !dialog.value.contains(document.activeElement)) {
        dialog.value.querySelector('button')?.focus()
      }
    }
  }
}

function startTime(item) {
  const stamp = formatTime(item.started_at)
  return singleDay.value ? stamp.split(' ').at(-1) : stamp
}

function backdropClick(event) {
  if (event.target !== dialog.value) return
  const bounds = dialog.value.getBoundingClientRect()
  if (event.clientX < bounds.left || event.clientX > bounds.right ||
      event.clientY < bounds.top || event.clientY > bounds.bottom) requestClose()
}

function trapFocus(event) {
  if (event.key !== 'Tab') return
  const controls = [...dialog.value.querySelectorAll('button:not(:disabled)')]
    .filter(element => element.getClientRects().length)
  const first = controls[0], last = controls.at(-1)
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}

onMounted(() => {
  previousFocus = document.activeElement
  previousOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  dialog.value.showModal()
  load()
})
onBeforeUnmount(() => {
  controller?.abort()
  window.clearTimeout(closeTimer)
  dialog.value?.close()
  document.body.style.overflow = previousOverflow
  nextTick(() => { if (previousFocus?.isConnected) previousFocus.focus({ preventScroll: true }) })
})
</script>

<template>
  <Teleport to="body">
    <dialog ref="dialog" class="modal program-history-dialog" :class="{ closing }" aria-labelledby="program-history-title"
      @cancel.prevent="requestClose" @keydown.esc.stop @keydown="trapFocus" @click="backdropClick">
      <header>
        <button class="modal-close" type="button" aria-label="关闭运行记录" :disabled="closing" @click="requestClose">×</button>
        <div class="history-title">
          <h2 id="program-history-title">运行记录 · {{ scope }}</h2>
        </div>
      </header>
      <div class="modal-body program-history-body" :aria-busy="loading">
        <div class="history-scope">
          <strong>{{ program.name }}</strong>
          <span v-if="!error && total">共 {{ total.toLocaleString() }} 次 · {{ successes === total ? '全部成功' : '成功 ' + successes.toLocaleString() + ' 次' }}</span>
        </div>
        <p v-if="loading && !items.length" role="status">正在读取运行记录…</p>
        <div v-else-if="error" class="history-error" role="alert">
          <p>{{ error }}</p><button class="button ghost compact" type="button" @click="load(page)" :disabled="offline">重试读取</button>
        </div>
        <p v-else-if="!items.length">该时间范围内暂无已开始的运行记录</p>
        <table v-else class="program-records" aria-label="程序运行记录">
          <thead><tr><th>开始时间</th><th>状态</th><th>耗时</th><th>触发方式</th></tr></thead>
          <tbody>
            <template v-for="item in items" :key="item.kind + ':' + item.id">
              <tr>
                <td>
                  <button class="record-toggle" type="button" :aria-expanded="expanded === item"
                    :aria-label="startTime(item) + ' ' + item.task_name + ' 运行详情'" @click="expanded = expanded === item ? null : item">
                    <span aria-hidden="true">›</span>
                    <span class="record-label">
                      <time :datetime="item.started_at">{{ startTime(item) }}</time>
                      <small v-if="program.key === 'all'">{{ item.task_name }}</small>
                    </span>
                  </button>
                </td>
                <td><span class="record-result"><i class="status-dot" :class="item.status"></i>{{ programStatusLabel(item.status) }}</span></td>
                <td>{{ formatDuration(item.duration_ms) }}</td>
                <td>{{ sourceLabel(item.trigger_source) }}</td>
              </tr>
              <tr v-if="expanded === item" class="record-detail">
                <td colspan="4">
                  <strong>{{ item.task_name }}</strong>
                  <div class="record-facts">
                    <span>{{ item.kind === 'remote' ? 'Agent' : '主控' }} #{{ item.id }} · {{ item.host_name }}</span>
                    <span>结束 {{ formatTime(item.ended_at) }}</span>
                  </div>
                  <p v-if="item.error && item.status !== 'success'" class="record-error">{{ item.error }}</p>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>
      <footer class="pagination-bar">
        <span>{{ loading ? '正在读取…' : error ? '记录读取失败' : '北京时间' }}</span>
        <div>
          <button class="button ghost compact" type="button" :disabled="offline || (closing || loading || page <= 1)" @click="load(page - 1)">上一页</button>
          <strong>{{ page }} / {{ totalPages }}</strong>
          <button class="button ghost compact" type="button" :disabled="offline || (closing || loading || page >= totalPages)" @click="load(page + 1)">下一页</button>
        </div>
      </footer>
    </dialog>
  </Teleport>
</template>

<style scoped>
.program-history-dialog { position: fixed; inset: 0 0 0 auto; width: min(1180px, 75vw); max-width: 100vw; height: 100dvh; max-height: 100dvh; padding: 0; margin: 0; border: 0; border-left: 1px solid var(--border); border-radius: 0; box-shadow: -8px 0 32px rgba(17, 24, 20, .1); animation: program-drawer-in 200ms ease-out; }
.program-history-dialog::backdrop { background: rgba(17, 24, 20, .42); backdrop-filter: none; animation: program-backdrop-in 200ms ease-out; }
.program-history-dialog.closing { pointer-events: none; animation: program-drawer-out 180ms ease-in forwards; }
.program-history-dialog.closing::backdrop { animation: program-backdrop-out 180ms ease-in forwards; }
.program-history-dialog:not([open]) { display: none; }
.program-history-dialog > header { min-height: 64px; justify-content: flex-start; align-items: center; gap: 12px; padding: 16px 24px; }
.history-title { min-width: 0; }
.history-title h2 { overflow-wrap: anywhere; font-size: 18px; }
.program-history-body { display: block; min-height: 0; padding: 0; }
.program-history-body > p, .history-error { padding: 24px; }
.history-scope { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; padding: 16px 24px; color: var(--muted); font-size: 13px; }
.history-scope strong { color: var(--ink); font-weight: 500; font-size: 14px; overflow-wrap: anywhere; }
.history-error p { color: #a83e2c; overflow-wrap: anywhere; }
.program-records { width: calc(100% - 48px); margin: 0 24px; font-variant-numeric: tabular-nums; font-size: 14px; }
.program-records th { position: sticky; top: 0; z-index: 1; font-weight: 500; }
.program-records td { height: 50px; padding-block: 6px; }
.record-toggle { display: flex; align-items: center; gap: 10px; padding: 4px 0; border: 0; color: inherit; background: transparent; font-size: inherit; cursor: pointer; text-align: left; }
.record-toggle > span:first-child { font: 20px/1 Arial, sans-serif; color: var(--muted); }
.record-toggle[aria-expanded=true] > span:first-child { transform: rotate(90deg); }
.record-label small { display: block; max-width: min(36vw, 400px); overflow-wrap: anywhere; color: var(--muted); font-size: 12px; }
.record-toggle:hover, .record-toggle[aria-expanded=true] { color: var(--brand-strong); }
.record-result { display: flex; align-items: center; gap: 8px; }
.record-detail td { background: var(--surface-subtle); overflow-wrap: anywhere; }
.record-detail strong { font-weight: 500; }
.record-facts { display: flex; flex-wrap: wrap; gap: 4px 20px; margin: 4px 0; color: var(--muted); font-size: 13px; }
.record-error { margin: 8px 0; white-space: pre-wrap; font-size: 13px; color: #a83e2c; }
.program-history-dialog > footer { justify-content: space-between; align-items: center; padding: 12px 24px; }
.program-history-dialog > footer .button { min-width: auto; }
@keyframes program-drawer-in { from { transform: translateX(100%); } to { transform: translateX(0); } }
@keyframes program-drawer-out { from { transform: translateX(0); } to { transform: translateX(100%); } }
@keyframes program-backdrop-in { from { opacity: 0; } to { opacity: 1; } }
@keyframes program-backdrop-out { from { opacity: 1; } to { opacity: 0; } }
@media (max-width: 1000px) {
  .program-history-dialog { width: 100vw; }
}
@media (max-width: 720px) {
  .program-history-dialog > header, .history-scope, .program-history-dialog > footer { padding: 16px; }
  .history-title h2 { font-size: 17px; }
  .program-records { width: calc(100% - 20px); margin: 0 10px; font-size: 12px; }
  .program-records th, .program-records td { padding-inline: 5px; font-size: 12px; }
  .record-toggle { gap: 4px; }
  .record-result { gap: 4px; }
  .program-history-dialog > footer { flex-wrap: wrap; gap: 8px; }
}
@media (prefers-reduced-motion: reduce) {
  .program-history-dialog, .program-history-dialog.closing,
  .program-history-dialog::backdrop, .program-history-dialog.closing::backdrop { animation: none; }
}
</style>
