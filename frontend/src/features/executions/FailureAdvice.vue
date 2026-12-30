<script setup>
import { computed } from 'vue'
import { unknownFailure } from '../../lib/today.js'

const props = defineProps({ reason: String, pending: Boolean, watchLayout: Boolean, detail: Object })

const analysis = computed(() => {
  if (props.detail) return props.detail
  const message = props.reason || unknownFailure
  const suffix = props.watchLayout && /（([^（）\n]+)）$/u.exec(message)
  return suffix ? { message: message.slice(0, suffix.index), note: suffix[1] } : { message }
})
</script>

<template>
  <p v-if="pending && (!reason || reason === unknownFailure)" class="reason-pending">正在补充原因…</p>
  <section v-else class="failure-reason" :class="{ 'watch-analysis': watchLayout }" aria-label="初步分析">
    <span>初步分析</span>
    <time v-if="analysis.day" :datetime="analysis.day">业务日期 {{ analysis.day }}</time>
    <dl v-if="analysis.steps" :title="reason">
      <template v-for="(step, index) in analysis.steps" :key="index">
        <dt>{{ step.label }}</dt>
        <dd>{{ step.message }}</dd>
      </template>
    </dl>
    <strong v-else :title="reason || unknownFailure">{{ analysis.message }}<small v-if="analysis.note">（{{ analysis.note }}）</small></strong>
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
.watch-analysis {
  display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 5px 12px;
  margin-top: 16px; padding: 11px 16px 12px 14px;
  border: 0; border-left: 3px solid #da7559; border-radius: 3px 9px 9px 3px;
  background: #fcf8f5; color: #24342d; line-height: 20px;
}
.watch-analysis span { color: #a64328; }
.watch-analysis time { font-size: 12.5px; font-weight: 400; color: #68746c; }
.watch-analysis strong, .watch-analysis dl {
  grid-column: 1 / -1; font-size: 14px; font-weight: 400; line-height: 23px; text-wrap: pretty;
}
.watch-analysis dl {
  margin: 0; display: grid; grid-template-columns: fit-content(40%) minmax(0, 1fr);
  gap: 4px 14px; overflow-wrap: anywhere;
}
.watch-analysis dt { font-weight: 500; }
.watch-analysis dd { margin: 0; }
.watch-analysis small {
  display: inline-block; max-width: 100%; vertical-align: top;
  font-size: 13px; color: #516158; text-wrap: balance;
}
.reason-pending { margin-top: 12px; font-size: 13px; color: var(--muted); }
</style>
