<script setup>
import { ref } from 'vue'
import { offline } from '../../lib/connection'
import { useWorkspaceContext } from '../../workspace/context'

const props = defineProps({ task: { type: Object, required: true } })
const { toggleTask } = useWorkspaceContext()
const pending = ref(false)

async function toggle() {
  if (pending.value || offline.value) return
  pending.value = true
  try { await toggleTask(props.task) }
  finally { pending.value = false }
}
</script>

<template>
  <button class="plan-state" :class="{ enabled: task.enabled }" type="button" role="switch"
    :aria-checked="!!task.enabled" :aria-label="task.name + '启用状态'"
    :disabled="offline || pending" @click="toggle">
    <i aria-hidden="true"></i>{{ task.enabled ? '已启用' : '已停用' }}
  </button>
</template>

<style scoped>
.plan-state {
  display:inline-flex; align-items:center; white-space:nowrap; gap:8px; min-height:36px;
  padding:0; border:0; border-radius:7px; cursor:pointer;
  font-size:14px; font-weight:600; line-height:1.4; color:#536259; background:transparent;
}
.plan-state i {
  width:36px; height:20px; padding:2px; border-radius:12px; background:#84928a;
  box-shadow:inset 0 0 0 1px rgb(0 0 0 / 6%); transition:background-color 140ms ease;
}
.plan-state i::after {
  content:''; display:block; width:16px; height:16px; border-radius:50%; background:white;
  box-shadow:0 1px 3px rgb(12 37 22 / 24%); transition:transform 140ms ease;
}
.plan-state.enabled { color:var(--brand-strong) }
.plan-state.enabled i { background:var(--brand) }
.plan-state.enabled i::after { transform:translateX(16px) }
.plan-state:hover:not(:disabled) { background:rgb(50 91 63 / 7%) }
.plan-state:focus-visible { outline:2px solid var(--brand); outline-offset:2px }
.plan-state:disabled { cursor:not-allowed; opacity:.6 }
@media (prefers-reduced-motion:reduce) { .plan-state i, .plan-state i::after { transition:none } }
</style>
