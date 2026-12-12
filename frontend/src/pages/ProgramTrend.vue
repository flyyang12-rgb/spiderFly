<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { offline } from '../lib/connection.js'

const props = defineProps({ series: { type: Array, required: true }, name: { type: String, required: true } })
const emit = defineEmits(['open'])
const chart = ref(null)
const width = ref(500)
const height = ref(180)
const hovered = ref(null)
const last = computed(() => props.series.length - 1)
const step = computed(() => {
  const rough = Math.max(1, ...props.series.map(day => day.calls)) / 4
  const magnitude = 10 ** Math.floor(Math.log10(rough))
  return Math.max(1, Math.ceil(rough / magnitude) * magnitude)
})
const ticks = computed(() => Array.from({ length: 5 }, (_, i) => i * step.value))
const left = computed(() => Math.max(31, String(step.value * 4).length * 8 + 9))
const right = computed(() => width.value - 20)
const bottom = computed(() => height.value - 31)
const y = count => bottom.value - (bottom.value - 12) * count / (step.value * 4)
const points = computed(() => props.series.map((day, i) => ({
  ...day, x: left.value + (right.value - left.value) * i / last.value, y: y(day.calls),
  cancelled: day.completed - day.successes - day.failures - day.timeouts,
  pending: day.calls - day.completed,
})))
const labels = computed(() => {
  const compact = right.value - left.value < 290
  const slots = compact ? 3 : (last.value === 6 ? 6 : 5)
  return Array.from({ length: slots + 1 }, (_, i) => points.value[Math.round(i * last.value / slots)])
})
const line = computed(() => points.value.slice(0, -1).map(p => p.x + ',' + p.y).join(' '))
const yesterday = computed(() => points.value.at(-2))
const today = computed(() => points.value.at(-1))
const active = computed(() => points.value[hovered.value] || today.value)
const weekday = computed(() => '周' + '日一二三四五六'[new Date(active.value.date).getUTCDay()])
const tipPosition = computed(() => {
  const { x, y } = active.value
  const w = Math.min(198, width.value)
  const offset = x + 12 + w <= width.value ? x + 12 : x - 12 - w
  const top = width.value < 420 ? (y < height.value / 2 ? height.value - 98 : 0)
    : Math.max(0, Math.min(height.value - 108, y - 36))
  return { width: w + 'px', left: Math.min(width.value - w, Math.max(0, offset)) + 'px', top: top + 'px' }
})

function indexAt(event) {
  const x = event.clientX - chart.value.getBoundingClientRect().left
  return Math.max(0, Math.min(last.value, Math.round((x - left.value) * last.value / (right.value - left.value))))
}

function chartKey(event) {
  const current = hovered.value ?? last.value
  const keys = { ArrowLeft: current - 1, ArrowRight: current + 1, Home: 0, End: last.value }
  if (event.key === 'Escape') hovered.value = null
  if (!Object.hasOwn(keys, event.key)) return
  event.preventDefault()
  hovered.value = Math.max(0, Math.min(last.value, keys[event.key]))
}

function open(event) {
  if (offline.value) return
  const point = event.detail ? points.value[indexAt(event)] : active.value
  hovered.value = null
  emit('open', point.date)
}

const observer = new ResizeObserver(([entry]) => {
  width.value = entry.contentRect.width
  height.value = entry.contentRect.height
})
onMounted(() => observer.observe(chart.value))
onBeforeUnmount(() => observer.disconnect())
</script>

<template>
  <button ref="chart" type="button" class="usage-chart" aria-haspopup="dialog" :aria-disabled="offline"
    :aria-label="name + '近' + series.length + '天每日调用次数，左右方向键选择日期，回车查看当天记录'"
    :aria-describedby="hovered === null ? undefined : 'program-day-tip'"
    @pointermove="hovered = indexAt($event)" @pointerleave="hovered = null" @blur="hovered = null"
    @focus="hovered = $event.target.matches(':focus-visible') ? last : null" @keydown="chartKey" @click="open">
    <svg width="100%" height="100%" aria-hidden="true">
      <g v-for="tick in ticks" :key="tick">
        <line :x1="left" :x2="right" :y1="y(tick)" :y2="y(tick)" class="chart-grid" />
        <text :x="left - 9" :y="y(tick) + 4" text-anchor="end">{{ tick }}</text>
      </g>
      <polygon :points="left + ',' + bottom + ' ' + line + ' ' + yesterday.x + ',' + bottom" class="chart-area" />
      <polyline :points="line" class="chart-line" />
      <line :x1="yesterday.x" :x2="today.x" :y1="yesterday.y" :y2="today.y" class="chart-line chart-partial" />
      <text v-for="point in labels" :key="point.date" :x="point.x" :y="height - 8" text-anchor="middle">
        {{ point.date === today.date ? '今日' : point.date.slice(5).replace('-', '/') }}
      </text>
      <line v-if="hovered !== null" :x1="active.x" :x2="active.x" y1="12" :y2="bottom" class="chart-cursor" />
      <circle :cx="active.x" :cy="active.y" r="4.8" class="chart-point" />
    </svg>
    <span v-if="hovered !== null" id="program-day-tip" class="day-tip" :style="tipPosition" role="tooltip" aria-live="polite">
      <strong>{{ active.date.slice(5).replace('-', '/') }} {{ active === today ? '今日' : weekday }}
        <span>{{ active.calls.toLocaleString() }} 次</span>
      </strong>
      <span class="day-counts">
        <span>成功 {{ active.successes }}</span><span>失败 {{ active.failures }}</span><span>超时 {{ active.timeouts }}</span>
        <span v-if="active.cancelled">已取消 {{ active.cancelled }}</span><span v-if="active.pending">未结束 {{ active.pending }}</span>
      </span>
      <span>{{ offline ? '连接恢复后可查看记录' : '点击图中日期查看记录' }}</span>
    </span>
  </button>
</template>

<style scoped>
.usage-chart { position: relative; display: block; flex: 1; min-height: 180px; width: 100%; padding: 0; border: 0; border-radius: 4px; background: transparent; cursor: pointer; font-variant-numeric: tabular-nums; }
.usage-chart[aria-disabled="true"] { cursor: default; }
.usage-chart svg { position: absolute; inset: 0; pointer-events: none; }
.usage-chart text { fill: var(--muted); font: 12px "Segoe UI", "Microsoft YaHei", sans-serif; }
.chart-grid { stroke: var(--border-soft); }
.chart-area { fill: var(--brand); fill-opacity: .055; }
.chart-line { fill: none; stroke: var(--brand); stroke-width: 2.3; stroke-linejoin: round; stroke-linecap: round; }
.chart-partial { stroke-dasharray: 5 5; }
.chart-cursor { stroke: var(--brand); stroke-dasharray: 3 3; opacity: .45; }
.chart-point { fill: var(--brand); stroke: var(--surface); stroke-width: 2; }
.day-tip { position: absolute; display: grid; gap: 5px; border: 1px solid var(--border); border-radius: 8px; padding: 9px 12px; box-shadow: 0 5px 20px rgba(27,53,35,.09); pointer-events: none; background: var(--surface); color: var(--muted); font-size: 12px; line-height: 1.5; text-align: left; }
.day-tip strong { display: flex; justify-content: space-between; color: var(--ink); font-size: 13px; font-weight: 600; }
.day-counts { display: flex; flex-wrap: wrap; gap: 2px 10px; }
</style>
