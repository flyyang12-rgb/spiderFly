<script setup>
defineProps({ family: String })
const pythonHalf = 'M7 6V5c0-2 1.6-3 5-3s5 1 5 3v3.5a3 3 0 0 1-3 3h-4A4 4 0 0 0 6 15.5V17H5c-2 0-3-1.6-3-5s1-5 3-5h7V6H7Z M10 4.6a.85.85 0 1 0-1.7 0 .85.85 0 1 0 1.7 0'
</script>

<template>
  <svg class="harness-icon" :class="family" viewBox="0 0 24 24" aria-hidden="true">
    <g v-if="family === 'python'" fill-rule="evenodd">
      <path :d="pythonHalf" fill="#5783a7" />
      <path :d="pythonHalf" fill="#e8ba55" transform="rotate(180 12 12)" />
    </g>
    <g v-else-if="family === 'codex'" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
      <rect x="3" y="3" width="18" height="18" rx="6" />
      <path d="m9 8-4 4 4 4m6-8 4 4-4 4m-2-9-2 14" />
    </g>
    <g v-else fill="currentColor">
      <path d="M4 3h16l-3.5 5H8zM9 9.5h7L5 22l3.6-9.1L4 9.5z"/>
    </g>
  </svg>
</template>

<style scoped>
.harness-icon{width:20px;height:20px;flex-shrink:0}.codex{color:#354940}.yingdao{color:#e95a38}
</style>
