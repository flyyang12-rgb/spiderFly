<script setup>
import { ref, watch } from 'vue'
import { unknownFailure } from '../../lib/today.js'

const props = defineProps({ reason: String, pending: Boolean, brief: Object })
const line = ref(null)
const expanded = ref(false)
const overflow = ref(false)

// Only make the line interactive if the whole summary does not fit.
watch([line, () => props.reason, () => props.brief?.message, () => props.brief?.note], ([el], _, cleanup) => {
  expanded.value = false
  overflow.value = false
  if (!el || !props.brief) return
  const observer = new ResizeObserver(() => {
    if (!expanded.value) overflow.value = el.scrollWidth > el.clientWidth + 1
  })
  observer.observe(el)
  cleanup(() => observer.disconnect())
}, { flush: 'post' })
</script>

<template>
  <p v-if="pending && (!reason || reason === unknownFailure)" class="reason-pending">正在补充原因…</p>
  <section v-else class="failure-reason" :class="{ 'watch-analysis': brief, expanded }" aria-label="初步分析">
    <span>初步分析</span>
    <strong v-if="brief" ref="line" :title="reason">{{ brief.message }}<small v-if="brief.note">（{{ brief.note }}）</small></strong>
    <strong v-else :title="reason || unknownFailure">{{ reason || unknownFailure }}</strong>
    <button v-if="overflow" type="button" :aria-expanded="expanded" :aria-label="expanded ? '收起初步分析' : '展开初步分析'"
      @click="expanded = !expanded"></button>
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
  position: relative; gap: 10px; margin-top: 16px; padding: 10px 14px;
  border: 0; border-left: 3px solid #da7559; border-radius: 3px 9px 9px 3px;
  background: #fcf8f5; color: #24342d; line-height: 22px;
}
.watch-analysis span { color: #a64328; }
.watch-analysis strong { flex: 1; font-weight: 400; }
.watch-analysis:not(.expanded) strong { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.watch-analysis small { font-size: inherit; color: #516158; }
.watch-analysis button {
  flex: none; align-self: center; width: 14px; height: 18px; padding: 0; border: 0;
  background: none; color: var(--muted); cursor: pointer;
}
.watch-analysis button::before { content: ''; position: absolute; inset: 0; }
.watch-analysis button::after {
  content: ''; display: block; margin: auto; width: 7px; height: 7px;
  border: solid currentColor; border-width: 0 1.5px 1.5px 0; transform: rotate(-45deg);
}
.watch-analysis.expanded button::after { transform: rotate(45deg); }
.reason-pending { margin-top: 12px; font-size: 13px; color: var(--muted); }
</style>
