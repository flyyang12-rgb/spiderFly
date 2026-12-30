<script setup>
import { computed } from 'vue'
import RunStatusBadge from './RunStatusBadge.vue'

const props = defineProps({
  entry: { type: Object, required: true },
  ready: { type: Boolean, default: true },
})

const icon = computed(() => {
  const { entry, ready } = props
  if (!ready) return 'neutral'
  if (entry.resolved) return 'resolved'
  if (entry.maintaining) return 'running'
  if (entry.issue) return 'failed'
  if (entry.success) return 'success'
  if (entry.state === 'unknown') return 'unknown'
  // An older personal trigger result can still be present without a run today.
  if (!entry.time && !entry.run) return entry.due ? 'waiting' : 'neutral'
  if (entry.recovered || ['running', 'stopping'].includes(entry.state)) return 'running'
  if (['pending', 'queued', 'preparing'].includes(entry.state)) return 'waiting'
  return entry.state === 'stopped' ? 'stopped' : 'neutral'
})

// The plan has its own column. This badge describes today's run.
const label = computed(() => {
  if (!props.ready) return '—'
  return props.entry.label === '已停用' ? '今日未运行' : props.entry.label
})
</script>

<template>
  <RunStatusBadge :status="icon">{{ label }}</RunStatusBadge>
</template>

<style scoped>
@container (900px <= width <= 1100px) {
  .auto-status .run-badge { padding-inline:2px }
}
</style>
