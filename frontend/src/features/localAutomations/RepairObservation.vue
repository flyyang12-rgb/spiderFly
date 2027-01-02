<script setup>
import { computed, ref } from 'vue'
import { request } from '../../lib/api'
import { offline } from '../../lib/connection'
import { formatMaintenanceTimings } from '../../lib/format'
import { maintenanceBadge } from './watches'

const props = defineProps({
  endpoint: String,
  enabled: Boolean,
  revision: [String, Number],
  label: String,
  note: String,
  timings: null,
  disabled: Boolean,
})
const emit = defineEmits(['refresh', 'expired'])
const busy = ref(false), error = ref('')
const badge = computed(() => maintenanceBadge(props.label))
const durations = computed(() => formatMaintenanceTimings(props.timings))

async function toggle() {
  if (!props.endpoint || busy.value || offline.value || props.disabled) return
  busy.value = true
  error.value = ''
  try {
    const desired = !props.enabled
    const result = await request(props.endpoint, {
      method: 'POST', body: JSON.stringify({ revision: props.revision, enabled: desired }),
    })
    if (result.enabled !== desired) {
      throw new Error('未收到自动维护状态，请刷新')
    }
    emit('refresh', result)
  } catch (e) {
    if (e.status === 401) emit('expired')
    else {
      error.value = e.message
      emit('refresh')
    }
  } finally { busy.value = false }
}
</script>

<template>
  <section class="maintenance-switch" :aria-label="endpoint ? '自动维护' : '维护记录'">
    <div class="setting">
      <h3 class="maintenance-title">{{ endpoint ? '自动维护' : '维护记录' }}</h3>
      <slot>
        <span v-if="badge" class="status-pill" :class="badge.tone" role="status">{{ badge.text }}</span>
      </slot>
      <slot name="action"></slot>
      <button v-if="endpoint" type="button" role="switch" aria-label="自动维护" :aria-checked="enabled"
        :disabled="busy || offline || disabled" :aria-busy="busy" @click="toggle">
        <span class="switch-label">{{ busy ? '正在核对…' : enabled ? '开启' : '关闭' }}</span>
        <i aria-hidden="true"></i>
      </button>
    </div>
    <small v-if="durations" class="maintenance-timings" aria-label="维护阶段耗时">{{ durations }}</small>
    <p v-if="note" class="maintenance-note">{{ note }}</p>
    <p v-if="error" class="maintenance-alert" role="alert">{{ error }}</p>
  </section>
</template>

<style scoped>
.maintenance-switch {
  margin: 18px 0 0;
  padding: 0;
  color: var(--muted);
  font-size: 13px;
}
.setting {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 9px;
}
.maintenance-title {
  flex: none;
  margin: 0;
  font-size: 14.5px;
  font-weight: 600;
  line-height: 1.45;
  color: #1c3327;
}
.setting button[role=switch] {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 28px;
  padding: 0;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
  line-height: 1;
  cursor: pointer;
  flex: none;
}
.setting button:disabled { opacity: .65; cursor: wait }
.setting button:focus-visible { outline: 2px solid rgba(0, 145, 57, .34); outline-offset: 3px }
.setting i {
  width: 34px;
  height: 19px;
  padding: 2px;
  border-radius: 999px;
  background: #9aa79f;
  box-shadow: inset 0 0 0 1px rgb(0 0 0 / 6%);
  transition: background-color 140ms ease;
  flex: none;
}
.setting i::after {
  content: '';
  display: block;
  width: 15px;
  height: 15px;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 2px rgb(12 37 22 / 26%);
  transition: transform 140ms ease;
}
.setting [aria-checked=true] { color: var(--brand-strong) }
.setting [aria-checked=true] i { background: var(--brand) }
.setting [aria-checked=true] i::after { transform: translateX(15px) }
.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 1px 9px;
  border-radius: 999px;
  border: 1px solid;
  font-size: 12.5px;
  font-weight: 500;
  line-height: 19px;
  min-width: 0;
  overflow-wrap: anywhere;
  text-wrap: balance;
}
.status-pill::before {
  content: '';
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  flex: none;
}
.status-pill.success { color: var(--state-success); background: #e8f7ee; border-color: #c9ebd6 }
.status-pill.manual { color: #b45309; background: #fff7ed; border-color: #fed7aa }
.status-pill.failed { color: var(--state-failed); background: #fff0ec; border-color: #f4c8c0 }
.status-pill.running { color: var(--state-running); background: #edf4fc; border-color: #c9def6 }
.status-pill.running::before { animation: status-pulse 1.8s ease-in-out infinite }
.maintenance-timings {
  display: block;
  margin-top: 5px;
  color: var(--muted);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.maintenance-note { margin: 6px 0 0; font-size: 13px; line-height: 1.55; overflow-wrap: anywhere }
.maintenance-alert {
  margin: 6px 0 0;
  color: #b63029;
  font-size: 13px;
  line-height: 1.55;
}
@keyframes status-pulse {
  0%, 100% { opacity: 1 }
  50% { opacity: .35 }
}
@media (prefers-reduced-motion: reduce) {
  .setting i, .setting i::after { transition: none }
  .status-pill.running::before { animation: none }
}
</style>
