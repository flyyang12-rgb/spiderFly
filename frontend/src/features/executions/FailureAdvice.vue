<script setup>
import { unknownFailure } from '../../lib/today.js'

defineProps({ reason: String, pending: Boolean })
</script>

<template>
  <p v-if="pending && (!reason || reason === unknownFailure)" class="reason-pending">正在补充原因…</p>
  <section v-else class="failure-reason" aria-label="初步分析">
    <span>初步分析</span><strong :title="reason || unknownFailure">{{ reason || unknownFailure }}</strong>
  </section>
</template>

<style scoped>
.failure-reason {
  display: flex; align-items: baseline; min-width: 0; gap: 12px;
  margin-top: 12px; padding: 10px 14px; border-radius: 10px;
  background: #fff8f6; border: 1px solid #f3d6cf; border-left: 3px solid #d4523d; color: #61261a;
  font-size: 13.5px; line-height: 1.6;
}
.failure-reason span { flex: none; color: #a83724; font-size: 13px; font-weight: 600; white-space: nowrap; }
.failure-reason strong { min-width: 0; font-weight: 500; overflow-wrap: anywhere; word-break: break-word; }
.reason-pending { margin-top: 12px; font-size: 13px; color: var(--muted); }
</style>
