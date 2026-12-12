<script setup>
import { computed, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import { offline, lastUpdate } from '../../lib/connection'
import { formatTime, timestampOf } from '../../lib/format'
import { useWorkspaceContext } from '../../workspace/context'
import { hostStateLabels } from '../hosts/useHosts'

const props = defineProps({ task: { type: Object, required: true }, inline: Boolean })
const { runningExecution, tasksLoaded, settings, isAdmin } = useWorkspaceContext()
const id = useId()
const trigger = ref(null)
const tip = ref(null)
const visible = ref(false)
const now = ref(0)
let delay
let tick
const remote = computed(() => props.task.target_host_id != null)
const name = computed(() => remote.value
  ? props.task.target_host_name || '宿主机 #' + props.task.target_host_id
  : '主控部署机')
const info = computed(() => {
  if (offline.value || !tasksLoaded.value) return { state: 'unknown' }
  if (remote.value) return props.task.target_host_status || { state: 'unknown' }
  if (!lastUpdate.value || settings.value.queue_worker !== 'running') return { state: 'unknown' }
  return { state: runningExecution.value ? 'running' : 'idle', task_name: runningExecution.value?.task_name }
})
const label = computed(() => ({
  idle: '在线空闲', running: '正在运行', offline: '电脑离线', unknown: '状态未知',
  non_dispatch: '在线，暂不可调度', uncertain: '运行状态待确认',
}[info.value.state] || hostStateLabels[info.value.state] || '状态未知'))
const heartbeat = computed(() => {
  const seen = timestampOf(info.value.last_seen_at)
  if (!seen) return '—'
  const seconds = Math.floor((now.value - seen) / 1000)
  return seconds >= 0 && seconds < 60 ? seconds + ' 秒前' : formatTime(seen)
})

function place() {
  if (!tip.value || !trigger.value) return
  const box = trigger.value.getBoundingClientRect()
  const clip = trigger.value.closest('.plan-scroll').getBoundingClientRect()
  if (box.bottom <= 0 || box.top >= innerHeight || box.right <= clip.left || box.left >= clip.right) {
    hide()
    return
  }
  const { width, height } = tip.value.getBoundingClientRect()
  const x = Math.max(8, Math.min(box.left + (box.width - width) / 2, innerWidth - width - 8))
  const y = box.top >= height + 16 ? box.top - height - 8 : Math.min(box.bottom + 8, innerHeight - height - 8)
  Object.assign(tip.value.style, { left: x + 'px', top: Math.max(8, y) + 'px' })
}
function outside(event) {
  if (!trigger.value?.contains(event.target)) hide()
}
function escape(event) {
  if (event.key !== 'Escape') return
  event.preventDefault()
  event.stopPropagation()
  hide()
}
function show() {
  clearTimeout(delay)
  if (visible.value) return
  visible.value = true
  now.value = Date.now()
  nextTick(place)
  if (remote.value && isAdmin.value) tick = setInterval(() => { now.value = Date.now() }, 1000)
  window.addEventListener('scroll', place, true)
  window.addEventListener('resize', place)
  document.addEventListener('pointerdown', outside, true)
  document.addEventListener('keydown', escape, true)
}
function hover(event) {
  if (event.pointerType === 'mouse') delay = setTimeout(show, 320)
}
function hide() {
  clearTimeout(delay)
  clearInterval(tick)
  if (!visible.value) return
  visible.value = false
  window.removeEventListener('scroll', place, true)
  window.removeEventListener('resize', place)
  document.removeEventListener('pointerdown', outside, true)
  document.removeEventListener('keydown', escape, true)
}
watch([info, name, heartbeat], () => { if (visible.value) place() }, { flush: 'post' })
onBeforeUnmount(hide)
</script>

<template>
  <div v-if="inline" class="host-summary">
    <span>{{ name }}</span>
    <span class="task-host" :data-state="info.state"><i aria-hidden="true"></i>{{ label }}</span>
    <small v-if="remote && isAdmin">最近心跳 {{ formatTime(task.target_host_status?.last_seen_at) }}</small>
  </div>
  <button v-else ref="trigger" type="button" class="task-host" :data-state="info.state"
    :aria-label="name + '，' + label" :aria-describedby="visible ? id : undefined"
    @pointerenter="hover" @pointerleave="$event.pointerType === 'mouse' && hide()"
    @focus="show" @blur="hide" @click="show">
    <i aria-hidden="true"></i><span>{{ name }}</span>
  </button>
  <Teleport to="body">
    <div v-if="visible" ref="tip" :id="id" class="task-host-tip" role="tooltip">
      <strong>{{ name }}</strong>
      <dl>
        <dt>运行状态</dt><dd>{{ label }}</dd>
        <template v-if="!remote || isAdmin">
          <dt>当前任务</dt><dd>{{ info.task_name || '—' }}</dd>
          <template v-if="remote">
            <dt>最近心跳</dt><dd>{{ heartbeat }}</dd>
            <dt>Agent 版本</dt><dd>{{ info.agent_version || '—' }}</dd>
          </template>
        </template>
      </dl>
    </div>
  </Teleport>
</template>

<style scoped>
.task-host {
  --dot: #89948c; --edge: var(--border); --fill: var(--surface-subtle);
  display: inline-flex; align-items: center; gap: 5px; max-width: 168px; height: 28px;
  margin: 0 -7px; padding: 0 5px; vertical-align: middle; white-space: nowrap;
  font: inherit; font-size: 13px; color: var(--ink); border: 1px solid var(--edge);
  border-radius: 7px; background: var(--fill); cursor: help;
}
.task-host[data-state="idle"] { --dot: var(--brand); --edge: #cde7d5; --fill: #f4faf6; }
.task-host:is([data-state="running"], [data-state="stopping"], [data-state="upgrading"]) {
  --dot: #d38717; --edge: #efdcba; --fill: #fffbf2;
}
.task-host[data-state="offline"] { --dot: #d44c3c; --edge: #f2d2cc; --fill: #fff6f4; }
.task-host:hover { border-color: var(--dot); }
.task-host:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.task-host i { width: 7px; height: 7px; border-radius: 50%; background: var(--dot); flex: none; }
.task-host span { overflow: hidden; text-overflow: ellipsis; }
.host-summary { display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: center; }
.host-summary .task-host { height: 24px; margin: 0; border-color: var(--edge); font-size: 12px; cursor: default; }
.host-summary small { width: 100%; font-size: 12px; color: var(--muted); }
.task-host-tip {
  position: fixed; z-index: 1200; pointer-events: none; width: min(232px, calc(100vw - 16px));
  padding: 12px 14px; border: 1px solid #36413a; border-radius: 6px;
  color: #fff; background: #242d27; font-size: 12px; line-height: 1.6; overflow-wrap: anywhere;
  box-shadow: 0 4px 14px #152c1b24;
}
.task-host-tip strong { display: block; font-weight: 600; }
.task-host-tip dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 4px 12px;
  margin: 8px 0 0; padding-top: 8px; border-top: 1px solid #ffffff26; }
.task-host-tip dt { color: #becbc2; }
.task-host-tip dd { margin: 0; text-align: right; font-variant-numeric: tabular-nums; }
</style>
