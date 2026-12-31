<script setup>
import WorkspaceIcon from './components/WorkspaceIcon.vue'
import { controllerFetch, offline } from './lib/connection.js'
import { useVisibleInterval } from './lib/useVisibleTimer.js'
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

defineProps({ canManage: Boolean })
const emit = defineEmits(['open-task', 'open-execution', 'open-remote-run'])
const state = ref({ items: [], unread_count: 0 })
const open = ref(false)
const error = ref('')
const noticeTrigger = ref(null)
const noticeDialog = ref(null)
let previousFocus = null
let alive = true
let loading = false

async function load() {
  if (loading) return
  loading = true
  try {
    const response = await controllerFetch('/api/maintenance/notices', { credentials: 'include' })
    if (!response.ok) throw new Error('维护提醒暂时无法载入')
    const data = await response.json()
    const items = (data.t3 || []).map((item) => ({ ...item, notice_key: `t3:${item.id}` }))
    const unread_count = typeof data.t3_unread === 'number'
      ? data.t3_unread
      : items.filter((item) => !item.read_at).length
    if (!alive) return
    state.value = { items, unread_count }
    error.value = ''
  } catch (cause) {
    if (alive) error.value = cause.message
  } finally {
    loading = false
  }
}

async function read(item) {
  try {
    const response = await controllerFetch(`/api/maintenance/t3-notices/${item.id}/read`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    })
    if (!response.ok) throw new Error('未能标记已读，请重试')
    await load()
  } catch (cause) {
    error.value = cause.message
  }
}

function noticeKeydown(event) {
  if (event.key === 'Escape') {
    event.preventDefault()
    open.value = false
    return
  }
  if (event.key !== 'Tab') return
  const targets = [...noticeDialog.value.querySelectorAll('button:not(:disabled), a[href], [tabindex="0"]')]
    .filter((target) => target.getClientRects().length)
  if (!targets.length) {
    event.preventDefault()
    noticeDialog.value.focus()
    return
  }
  const first = targets[0]
  const last = targets[targets.length - 1]
  if (event.shiftKey && (document.activeElement === first || document.activeElement === noticeDialog.value)) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && (document.activeElement === last || document.activeElement === noticeDialog.value)) {
    event.preventDefault()
    first.focus()
  }
}

watch(open, async (shown) => {
  if (shown) {
    previousFocus = document.activeElement
    await nextTick()
    if (open.value) noticeDialog.value?.focus()
  } else if (previousFocus?.isConnected) {
    previousFocus.focus()
  }
})

onMounted(load)
useVisibleInterval(load, 6000)
onBeforeUnmount(() => { alive = false })
</script>

<template>
  <button ref="noticeTrigger" class="button ghost compact" type="button" @click="open = true; load()" :disabled="offline">
    <WorkspaceIcon name="bell" />维护提醒<span v-if="state.unread_count" class="notice-count">{{ state.unread_count }}</span>
  </button>
  <div v-if="open" class="modal-layer notices-layer" @mousedown.self="open = false">
    <section ref="noticeDialog" class="notices-dialog" role="dialog" aria-modal="true" aria-labelledby="maintenance-notices-title" tabindex="-1" @keydown="noticeKeydown">
      <header class="notices-header">
        <h2 id="maintenance-notices-title">维护提醒</h2>
        <button type="button" class="modal-close" aria-label="关闭维护提醒" @click="open = false">×</button>
      </header>
      <div class="notices-body">
        <p v-if="error" class="notices-error" role="alert">{{ error }}</p>
        <p v-if="!error && !state.items.length" class="notices-empty">今日暂无维护提醒</p>
        <article v-for="item in state.items" :key="item.notice_key" :class="{ unread: !item.read_at }">
          <div class="notice-item-heading">
            <strong>{{ item.task_name }}</strong>
            <span v-if="!item.read_at" class="notice-unread">未读</span>
            <small>{{ new Date(item.occurred_at).toLocaleString('zh-CN') }}</small>
          </div>
          <span class="notice-status"><i class="notice-dot" :class="item.status"></i>{{ item.status_label }}</span>
          <p>{{ item.message }}</p>
          <div class="notice-item-actions">
            <button v-if="item.trial_kind === 'local' && item.trial_run_id" type="button" class="button ghost compact" @click="open = false; emit('open-execution', item.trial_run_id)">查看重跑日志</button>
            <button v-if="item.trial_kind === 'remote' && item.trial_run_id && canManage" type="button" class="button ghost compact" @click="open = false; emit('open-remote-run', item.trial_run_id)">查看远程运行</button>
            <button v-if="!item.read_at" type="button" class="button secondary compact" @click="read(item)" :disabled="offline">标为已读</button>
            <span v-else>已读</span>
          </div>
        </article>
      </div>
    </section>
  </div>
</template>

<style scoped>
.notice-count { margin-left: 6px; padding: 2px 6px; border-radius: 6px; background: #eaf6ed; color: #00752e; font-size: var(--workspace-caption); }
.notices-layer { z-index: 65; padding: 20px; }
.notices-dialog { display: flex; flex-direction: column; width: min(730px, 100%); max-height: min(780px, calc(100dvh - 40px)); overflow: hidden; border: 1px solid #dfe3df; border-radius: 12px; background: #fff; box-shadow: 0 16px 48px #2218141a; outline: none; }
.notices-header { display: flex; align-items: center; justify-content: space-between; flex: 0 0 auto; gap: 16px; padding: 20px 24px; border-bottom: 1px solid #ecefec; }
.notices-header h2 { margin: 0; color: #221814; font-size: 20px; line-height: 26px; }
.notices-body { min-height: 0; padding: 0 24px; overflow: auto; overscroll-behavior: contain; }
.notices-dialog article { padding: 20px 0; }
.notices-dialog article + article { border-top: 1px solid #ecefec; }
.notice-item-heading { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.notice-item-heading strong { min-width: 0; color: #221814; font-size: var(--ui-heading); overflow-wrap: anywhere; }
.notice-item-heading small { margin-left: auto; color: #757a75; font-size: var(--workspace-caption); }
.notice-unread { color: #00752e; font-size: var(--workspace-caption); }
.notice-status { display: inline-flex; align-items: center; gap: 6px; margin-top: 8px; color: #656d65; font-size: var(--workspace-caption); line-height: 20px; overflow-wrap: anywhere; }
.notice-dot { width: 7px; height: 7px; border-radius: 50%; flex: none; background: #757a75; }
.notice-dot.succeeded { background: #0d994e; }
.notice-dot.human, .notice-dot.banned { background: #d98218; }
.notice-dot.failed { background: #cf3c2d; }
.notices-dialog article p { margin: 8px 0 0; color: #292b28; font-size: var(--workspace-body); line-height: 1.75; white-space: pre-wrap; overflow-wrap: anywhere; }
.notice-item-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px; margin-top: 12px; }
.notice-item-actions > span { color: #757a75; font-size: var(--workspace-caption); }
.notices-error { margin: 16px 0; padding: 12px; border: 1px solid #efd0c6; border-radius: 8px; background: #fff4f0; color: #a53721; font-size: var(--workspace-body); overflow-wrap: anywhere; }
.notices-empty { padding: 40px 0; color: #757a75; font-size: var(--workspace-body); text-align: center; }
.notices-dialog :is(button, a):focus-visible { outline: 3px solid #00913940; outline-offset: 2px; }
@media (max-width: 480px) { .notices-layer { padding: 10px; } .notices-dialog { max-height: calc(100dvh - 20px); } .notices-header { padding: 16px; } .notices-body { padding: 0 16px; } .notice-item-heading small { flex-basis: 100%; margin: 0; } }
</style>
