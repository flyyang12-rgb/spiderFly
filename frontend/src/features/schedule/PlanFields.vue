<script setup>
import FieldHelp from '../../components/FieldHelp.vue'
import UiSelect from '../../components/UiSelect.vue'
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue'
import { request } from '../../lib/api'
import { formatClock, formatTime, shanghaiDateKey, timestampOf, triggerConfig } from '../../lib/format'
import { useVisibleTimer } from '../../lib/useVisibleTimer.js'
import { weekdayOptions } from '../../lib/constants'

const props = defineProps({
  form: { type: Object, required: true },
  creating: Boolean, enabled: { type: Boolean, default: true },
  disabled: Boolean, remote: Boolean, identity: { type: [String, Number], default: '' },
})
const emit = defineEmits(['unauthorized'])
const intervalId = useId()
const intervalUnits = [
  { value: 'seconds', label: '秒' }, { value: 'minutes', label: '分钟' },
  { value: 'hours', label: '小时' }, { value: 'days', label: '天' },
]
const unitLabel = computed(() => intervalUnits.find(unit => unit.value === props.form.interval_unit)?.label)
const scheduled = computed(() => props.form.trigger_type !== 'manual')
const lastType = ref(scheduled.value ? props.form.trigger_type : props.form.saved_trigger_type || 'daily')
const times = ref([]), error = ref(''), loading = ref(false)
const previewAfter = ref(0)
const dayMs = 24 * 60 * 60 * 1000
const firstTime = computed(() => {
  const first = times.value[0]
  if (!first) return null
  const date = shanghaiDateKey(first)
  const today = shanghaiDateKey(previewAfter.value)
  const clock = formatClock(first)
  if (date === today) return { label: `今天 ${clock}` }
  if (date === shanghaiDateKey(previewAfter.value + dayMs)) return { label: `明天 ${clock}` }
  const [year, month, day] = date.split('-')
  const prefix = year === today.slice(0, 4) ? '' : year + '年'
  const weekday = new Date(first).toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai', weekday: 'short' })
  return {
    label: `${prefix}${Number(month)}月${Number(day)}日 ${weekday} ${clock}`,
    compact: `${prefix ? year + '/' : ''}${month}/${day} ${clock}`,
  }
})
const refresh = useVisibleTimer(preview)
let sequence = 0, timer, controller
function mode(enabled) { props.form.trigger_type = enabled ? lastType.value : 'manual' }
watch(() => props.form.trigger_type, type => { if (type !== 'manual') lastType.value = type })
watch(() => [props.identity, props.form.saved_trigger_type], () => {
  lastType.value = scheduled.value ? props.form.trigger_type : props.form.saved_trigger_type || 'daily'
})
function invalidate() {
  sequence++; window.clearTimeout(timer); controller?.abort(); refresh.stop()
  times.value = []; error.value = ''; loading.value = false
}
function preview() {
  invalidate()
  if (!['daily', 'weekly', 'monthly', 'cron'].includes(props.form.trigger_type)) return
  const current = sequence
  const body = JSON.stringify({ trigger_type: props.form.trigger_type, trigger_config: triggerConfig(props.form) })
  loading.value = true
  timer = window.setTimeout(async () => {
    controller = new AbortController()
    try {
      const result = await request('/schedules/preview-plan', { method: 'POST', body, signal: controller.signal })
      if (current !== sequence) return
      const after = timestampOf(result.after)
      const first = timestampOf(result.times?.[0])
      if (!after || first <= after) throw new Error('暂时无法预览执行时间')
      previewAfter.value = after
      times.value = result.times
      // Only refresh when the first slot passes or the Beijing calendar day changes.
      const midnight = Date.parse(shanghaiDateKey(after) + 'T00:00:00+08:00') + dayMs
      refresh.schedule(Math.min(first, midnight) - after)
    } catch (failure) {
      if (current !== sequence || failure.name === 'AbortError') return
      error.value = failure.message || '无法预览计划'
      if (failure.status === 401) emit('unauthorized')
    } finally { if (current === sequence) loading.value = false }
  }, 200)
}
watch(() => [props.identity, props.form.trigger_type, JSON.stringify(triggerConfig(props.form))], preview, { immediate: true })
onBeforeUnmount(invalidate)
</script>

<template>
  <fieldset class="plan-fields" :disabled="disabled">
    <legend>执行方式 <small v-if="scheduled && form.trigger_type !== 'interval'">北京时间</small></legend>
    <div class="plan-mode"><button type="button" :class="{ active: !scheduled }" :aria-pressed="!scheduled" @click="mode(false)">手动</button><button type="button" :class="{ active: scheduled }" :aria-pressed="scheduled" @click="mode(true)">定时</button></div>
    <template v-if="scheduled">
      <div class="plan-input-grid" :class="{ stacked: ['monthly', 'interval'].includes(form.trigger_type) }">
      <label class="field plan-type-field"><span>定时方式</span><UiSelect v-model="form.trigger_type" label="定时方式" :options="[{value:'interval',label:'间隔运行'},{value:'daily',label:'每日'},{value:'weekly',label:'每周'},{value:'monthly',label:'每月'},...(form.trigger_type === 'cron' ? [{value:'cron',label:'保留原计划',disabled:true}] : [])]" /></label>
      <div v-if="form.trigger_type === 'interval'" class="field plan-interval">
        <FieldHelp label="计时规则">
          <label :for="intervalId">运行间隔</label>
          <template #hint>
            启用后开始计时。每次运行结束后{{ form.interval_value > 0 ? '间隔 ' + form.interval_value + ' ' + unitLabel : '按所设间隔' }}再运行。
            手动运行也会重置计时，失败或取消后继续。排队和运行时不重复提交。
          </template>
        </FieldHelp>
        <div class="interval-inputs">
          <input :id="intervalId" v-model.number="form.interval_value" type="number" min="1" max="100000" step="1" required />
          <UiSelect v-model="form.interval_unit" label="间隔单位" :options="intervalUnits" />
        </div>
      </div>
      <label v-if="form.trigger_type === 'monthly'" class="field"><span>执行日期</span><UiSelect v-model="form.monthly_day" label="执行日期" required :options="[{value:1,label:'每月一号'},{value:'last',label:'每月最后一天'},...(form.monthly_day !== 'last' &amp;&amp; Number(form.monthly_day) > 1 ? [{value:form.monthly_day,label:'原计划：每月 ' + form.monthly_day + ' 号',disabled:true}] : [])]" /></label>
      <label v-if="form.trigger_type === 'daily'" class="field"><span>执行时间</span><input v-model="form.daily_time" type="time" required /></label>
      <label v-else-if="form.trigger_type === 'weekly'" class="field"><span>执行时间</span><input v-model="form.weekly_time" type="time" required /></label>
      <label v-else-if="form.trigger_type === 'monthly'" class="field"><span>执行时间</span><input v-model="form.monthly_time" type="time" required /></label>
      <fieldset v-if="form.trigger_type === 'weekly'" class="plan-weekdays"><legend>执行星期</legend><label v-for="day in weekdayOptions" :key="day.value"><input v-model="form.weekly_days" type="checkbox" :value="day.value" />周{{ day.label }}</label></fieldset>
      </div>
      <p v-if="form.trigger_type === 'monthly' && Number(form.monthly_day) >= 29" class="plan-help">当月没有该日期时跳过。</p>
      <p v-if="error" class="danger-text plan-help" role="alert">{{ error }}</p>
      <details v-if="form.trigger_type !== 'interval'" class="plan-times">
        <summary>
          <span v-if="!enabled">已停用</span>
          <span v-else-if="loading">正在计算…</span>
          <span v-else-if="firstTime">
            <time :datetime="times[0]" :title="firstTime.label"><span v-if="firstTime.compact" class="short-date">{{ firstTime.compact }}</span><span :class="{ 'long-date': firstTime.compact }">{{ firstTime.label }}</span></time>
            {{ creating ? '首次执行' : '下次执行' }}
          </span>
          <span :class="{ 'more-times': !enabled || loading || firstTime }"><span v-if="!enabled || loading || firstTime"> · </span>未来 5 次</span>
        </summary>
        <ol v-if="times.length"><li v-for="point in times" :key="point">{{ formatTime(point) }}</li></ol>
      </details>
    </template>
  </fieldset>
</template>

<style scoped>
.plan-fields { display: grid; gap: 12px; min-width: 0; margin: 0; padding: 0; border: 0; }
.plan-fields legend { width: 100%; padding: 0 0 6px; font-size: var(--workspace-body); font-weight: 600; }
.plan-fields legend small { float: right; font-weight: 400; color: var(--muted); font-size: var(--workspace-caption); padding-top: 2px; }
.plan-mode { display: inline-grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px; padding: 4px; border: 1px solid var(--border); border-radius: 10px; background: #eef2ef; }
.plan-mode button { min-height: 36px; padding: 6px 14px; border: 0; border-radius: 7px; color: var(--muted); background: transparent; font: inherit; font-size: var(--workspace-body); cursor: pointer; }
.plan-mode button.active { color: var(--brand-strong); background: var(--surface); box-shadow: 0 1px 4px rgba(30,60,38,.1); font-weight: 600; }
.plan-mode button:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.plan-input-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; align-items: start; }
.plan-input-grid.stacked .plan-type-field, .plan-interval { grid-column: 1 / -1; }
.interval-inputs { display: grid; grid-template-columns: minmax(0, 1fr) minmax(88px, 36%); gap: 10px; }
.interval-inputs input { width: 100%; }
.plan-weekdays { display: flex; grid-column: 1 / -1; flex-wrap: wrap; gap: 8px 12px; border: 0; padding: 0; margin: 0; min-width: 0; }
.plan-weekdays label { display: flex; gap: 4px; align-items: center; font-size: var(--workspace-body); cursor: pointer; }
.plan-weekdays input { accent-color: var(--brand); margin: 0; width: 15px; height: 15px; }
.plan-fields select, .plan-fields input { min-width: 0; max-width: 100%; }
.plan-help, .plan-times { margin: 0; font-size: var(--workspace-caption); overflow-wrap: anywhere; }
.plan-help:not(.danger-text), .plan-times { color: var(--muted); }
.plan-times summary { cursor: pointer; }
.plan-times { container-type: inline-size; }
.plan-times time { color: var(--brand-strong); font-weight: 500; }
.plan-times .short-date { display: none; }
@container (max-width: 248px) {
  .plan-times .more-times { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
}
@container (max-width: 300px) {
  .plan-times .short-date { display: inline; }
  .plan-times .long-date { display: none; }
}
.plan-times ol { margin: 8px 0 0; padding-left: 20px; line-height: 1.8; }
</style>
