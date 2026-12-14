<script setup>
import ExecutionHistory from './ExecutionHistory.vue'
</script>

<template>
  <section class="view-stack run-history-page">
    <ExecutionHistory />
  </section>
</template>

<style scoped>
.run-history-page { min-width: 0; grid-template-columns: minmax(0, 1fr); }
</style>
