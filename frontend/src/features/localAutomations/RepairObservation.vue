<script setup>
import { computed, ref, watch } from 'vue'
import { request } from '../../lib/api'
import { offline } from '../../lib/connection'
import { maintenanceBadge } from './watches'

const props = defineProps({
  endpoint: String,
  watchLayout: Boolean,
  enabled: Boolean,
  revision: [String, Number],
  label: String,
  note: String,
  disabled: Boolean,
})
const emit = defineEmits(['refresh', 'expired'])
const busy = ref(false), error = ref('')
const badge = computed(() => maintenanceBadge(props.label))
const detailLabel = { running: '维护中，查看进度', success: '维护成功，查看摘要', failed: '维护失败原因' }
const resultTitle = { running: '维护中，查看进度', success: '本次维护成功，查看摘要', failed: '本次维护失败，查看原因' }
const expanded = ref(false)
watch([() => props.label, () => props.note], () => { expanded.value = false })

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
  <section class="maintenance-switch" :class="{ 'watch-layout': watchLayout }" :aria-label="endpoint ? '自动维护' : '维护记录'">
    <div class="setting">
      <h3 class="maintenance-title">{{ endpoint ? '自动维护' : '维护记录' }}</h3>
      <slot v-if="!watchLayout">
        <span v-if="badge" class="status-pill" :class="badge.tone" role="status">{{ badge.text }}</span>
      </slot>
      <button v-if="endpoint" type="button" role="switch" aria-label="自动维护" :aria-checked="enabled"
        :title="watchLayout ? (enabled ? '自动维护已开启' : '自动维护已关闭') : undefined"
        :disabled="busy || offline || disabled" :aria-busy="busy" @click="toggle">
        <span v-if="!watchLayout || busy" class="switch-label">{{ busy ? '正在核对…' : enabled ? '开启' : '关闭' }}</span>
        <i aria-hidden="true"></i>
      </button>
      <template v-if="watchLayout && badge">
        <button v-if="$slots.details" type="button" class="status-toggle" :aria-expanded="expanded"
          :aria-label="detailLabel[badge.tone]" :title="expanded ? '收起详情' : resultTitle[badge.tone]"
          @click="expanded = !expanded">
          <span class="status-pill" :class="badge.tone" role="status">{{ badge.text }}</span>
        </button>
        <span v-else class="status-pill" :class="badge.tone" role="status">{{ badge.text }}</span>
      </template>
    </div>
    <slot v-if="expanded || !badge" name="details" />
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
.status-pill.failed { color: var(--state-failed); background: #fff0ec; border-color: #f4c8c0 }
.status-pill.running { color: var(--state-running); background: #edf4fc; border-color: #c9def6 }
.status-pill.running::before { animation: status-pulse 1.8s ease-in-out infinite }
.watch-layout { margin-top: 7px }
.watch-layout .setting { min-height: 42px; gap: 8px }
.watch-layout .setting button[role=switch] {
  margin-left: 0;
  padding: 0 4px;
  min-height: 42px;
  flex-direction: row-reverse;
}
.watch-layout .status-pill {
  padding: 0;
  border: 0;
  background: transparent;
  border-radius: 0;
  gap: 7px;
  font-size: 13.5px;
}
.watch-layout .setting > .status-pill, .status-toggle { margin-left: auto }
.status-toggle {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  min-height: 40px;
  padding: 0 0 0 8px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  cursor: pointer;
}
.status-toggle:hover { background: var(--surface-subtle) }
.status-toggle::after {
  content: '';
  width: 7px;
  height: 7px;
  margin-right: 4px;
  border: solid var(--muted);
  border-width: 0 1.5px 1.5px 0;
  transform: rotate(-45deg);
}
.status-toggle[aria-expanded=true]::after { transform: rotate(45deg) }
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
