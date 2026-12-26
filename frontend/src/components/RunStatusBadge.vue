<script setup>
defineProps({ status: { type: String, required: true }, plain: Boolean })

const check = 'M5.5 9 8 11.5 12.7 6.5'
const clock = 'M9 5v4l3 1.5'
const question = 'M7 7a2 2 0 1 1 3 1.73Q9 9.3 9 10M9 12.6h.01'
const paths = {
  success: check, resolved: check,
  waiting: clock, pending: clock, preparing: clock, timeout: clock,
  unknown: question, uncertain: question,
  failed: 'M9 5.4v4M9 12.6h.01',
  running: 'M9 2a7 7 0 1 1-6.4 4',
  disabled: 'M7 6.8v4.4M11 6.8v4.4',
  stopped: 'M7 7h4v4H7z', stopping: 'M7 7h4v4H7z',
  cancelled: 'M6.7 6.7l4.6 4.6m0-4.6-4.6 4.6',
  neutral: 'M6.5 9h5',
}
</script>

<template>
  <span class="run-badge" :class="[status, { plain }]">
    <svg width="15" height="15" viewBox="0 0 18 18" fill="none" stroke="currentColor"
      stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <circle v-if="status !== 'running'" cx="9" cy="9" r="7"/>
      <path :d="paths[status] || question"/>
    </svg><slot />
  </span>
</template>

<style scoped>
.run-badge {
  display:inline-flex; align-items:center; justify-content:center; white-space:nowrap;
  min-width:80px; min-height:27px; padding:0 6px; gap:5px; color:#616e65; background:none;
  border:0; border-radius:7px; font-size:13px; font-weight:500; line-height:22px;
}
.run-badge::before { display:none }
svg { flex:none }
.run-badge:is(.success,.resolved) { color:#087642; background:#e7f7ed }
.run-badge:is(.failed,.timeout,.uncertain) { color:#b63029; background:#ffe7e3 }
.run-badge:is(.running,.preparing) { color:#165db7; background:#e7f1ff }
.run-badge:is(.disabled,.stopped,.cancelled) { color:#5d656d; background:#edf0f3 }
.run-badge:is(.waiting,.pending,.unknown,.stopping) { color:#945a0d; background:#fff4db }
.run-badge.plain {
  justify-content:flex-start; min-width:0; min-height:0; padding:0; background:none;
  color:var(--muted); font-weight:400;
}
.plain:is(.running,.preparing) { color:var(--brand-strong); font-weight:500 }
.plain:is(.failed,.timeout,.uncertain) { color:#b63029; font-weight:500 }
</style>
