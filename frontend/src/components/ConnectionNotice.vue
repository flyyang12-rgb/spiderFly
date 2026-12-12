<script setup>
import { computed, ref, watch } from 'vue'
import { checkConnection, checking, lastUpdate, offline, recovered } from '../lib/connection'

const target = ref(document.body)
const shown = computed(() => offline.value || Boolean(recovered.value))
const lastTime = computed(() => lastUpdate.value?.toLocaleString('zh-CN', {
  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
}))

// A native modal makes content outside it inert, including the retry button.
watch(shown, (visible, _, cleanup) => {
  if (!visible) return
  const sync = () => { target.value = [...document.querySelectorAll('dialog:modal')].at(-1) || document.body }
  sync()
  const observer = new MutationObserver(sync)
  observer.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['open'] })
  cleanup(() => { observer.disconnect(); target.value = document.body })
}, { immediate: true })
</script>

<template>
  <Teleport v-if="shown" :to="target">
    <div class="connection-notice" :class="{ disconnected: offline }" role="status" aria-live="polite" aria-atomic="true">
      <i aria-hidden="true"></i>
      <div v-if="offline">
        <strong class="wide-label">暂时无法连接主控，正在自动重连…</strong>
        <strong class="short-label">主控重连中…</strong>
        <small v-if="lastTime">上次更新 <span class="wide-label">{{ lastTime.slice(0, -8) }}</span>{{ lastTime.slice(-8) }}</small>
      </div>
      <strong v-else>{{ recovered }}</strong>
      <button v-if="offline" type="button" :disabled="checking" @click="checkConnection">{{ checking ? '重连中…' : '立即重试' }}</button>
    </div>
  </Teleport>
</template>

<style scoped>
.connection-notice {
  position: fixed; z-index: 10000; inset: max(12px, env(safe-area-inset-top)) auto auto 50%;
  transform: translateX(-50%); width: max-content; max-width: calc(100vw - 24px);
  display: flex; align-items: center; gap: 12px; padding: 10px 16px;
  color: var(--brand-strong); background: #f0faf3; border: 1px solid #bfdfca;
  box-shadow: 0 4px 16px #192b2114; border-radius: 10px; font-size: 14px; line-height: 1.5;
  pointer-events: none;
}
.connection-notice.disconnected { color: #804505; border-color: #eed6aa; background: #fffaee; }
.connection-notice i { flex: 0 0 7px; height: 7px; border-radius: 50%; background: currentColor; }
.connection-notice strong { font-weight: 500; }
.connection-notice .short-label { display: none; }
.connection-notice small { display: block; font-size: 12px; color: #7c6242; }
.connection-notice button {
  pointer-events: auto; white-space: nowrap; color: inherit; border: 1px solid #ddc398;
  background: var(--surface); padding: 0 10px; border-radius: 6px; height: 32px; font-size: 13px;
}
.connection-notice button:hover:not(:disabled) { border-color: currentColor; }
@media (max-width: 720px) {
  .connection-notice { top: 68px; gap: 6px; padding: 6px 8px; font-size: 13px; }
  .connection-notice .short-label { display: inline; }
  .connection-notice .wide-label { display: none; }
  .connection-notice small { font-size: 11px; }
  .connection-notice button { padding: 0 6px; }
}
@media (max-width: 540px) {
  .connection-notice { left: auto; right: 8px; transform: none; }
  .connection-notice i { display: none; }
}
</style>
