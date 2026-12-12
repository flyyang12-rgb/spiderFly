<script setup>
import ExecutionHistory from './ExecutionHistory.vue'
</script>

<template>
  <section class="view-stack run-history-page">
    <ExecutionHistory>
      <template #scope-help>
        <details class="run-history-help">
          <summary>记录范围</summary>
          <p>按北京时间查询主控和远程电脑的提交记录。已永久删除的电脑及其记录不在此显示。普通成员只能查看已开始的远程运行摘要。</p>
        </details>
      </template>
    </ExecutionHistory>
  </section>
</template>

<style scoped>
.run-history-page { min-width: 0; grid-template-columns: minmax(0, 1fr); }
.run-history-help { min-width: 0; color: var(--muted); font-size: 12px; }
.run-history-help summary { cursor: pointer; }
.run-history-help p { margin: 8px 0 0; max-width: 440px; color: var(--muted); line-height: 20px; overflow-wrap: anywhere; }
</style>
