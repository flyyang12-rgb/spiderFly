<script setup>
import { tableLabel } from '../lib/format'

defineProps({ tables: { type: Array, required: true } })
defineEmits(['open'])
</script>

<template>
  <span class="auto-tables" :title="tables.join('、')">
    <span>{{ tableLabel(tables[0]) || '—' }}</span>
    <button v-if="tables.length > 1" type="button" :aria-label="`查看全部 ${tables.length} 张关联表`"
      @click="$emit('open')">+{{ tables.length - 1 }}</button>
  </span>
</template>

<style scoped>
.auto-tables {
  display:flex; align-items:center; gap:6px; min-width:0; color:var(--muted);
  font-family:var(--list-data-font); font-size:14px; font-variant-numeric:tabular-nums;
}
.auto-tables > span { white-space:nowrap; overflow:hidden; text-overflow:ellipsis }
.auto-tables button { flex:none; min-width:26px; padding:2px 5px; border:0; border-radius:5px; background:#f0f4f1; color:inherit; font-size:12px; font-variant-numeric:tabular-nums; cursor:pointer }
.auto-tables button:is(:hover,:focus-visible) { color:var(--brand-strong); background:var(--brand-soft) }
</style>
