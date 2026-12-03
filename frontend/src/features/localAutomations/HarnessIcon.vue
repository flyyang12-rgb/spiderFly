<script setup>
defineProps({ family: String })
</script>

<template>
  <svg class="harness-icon" :class="family" viewBox="0 0 24 24" aria-hidden="true">
    <g v-if="family === 'codex'" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
      <rect x="3" y="3" width="18" height="18" rx="6" />
      <path d="m9 8-4 4 4 4m6-8 4 4-4 4m-2-9-2 14" />
    </g>
    <g v-else-if="family === 'deepseek'">
      <path fill="currentColor" d="M3 8c1-3 3-4 5-3l2 3c5-2 9 0 10 3l3-2-1 5-3 1c-3 6-13 6-16-1C1 12 1 9 3 8Z" />
      <circle cx="7" cy="11" r="1" fill="white" />
      <path d="m11 15 3 4" stroke="white" stroke-width="1.4" stroke-linecap="round" />
    </g>
    <g v-else fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
      <path d="M17 4a9 9 0 1 0 3 12M9 9a4 4 0 1 0 6 6l4 5M15 4l5-1-1 5" />
    </g>
  </svg>
</template>

<style scoped>
.harness-icon{width:22px;height:22px;flex-shrink:0}.codex{color:#354940}.deepseek{color:#4d6bfe}.qoder{color:#12a779}
</style>
