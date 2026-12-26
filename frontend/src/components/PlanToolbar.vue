<script setup>
import { offline } from '../lib/connection'
import WorkspaceIcon from './WorkspaceIcon.vue'

defineProps({
  tabs: Array, tabLabel: String, periods: Array, period: String,
  errorsOnly: Boolean, issueCount: Number, placeholder: String, refreshing: Boolean,
})
const tab = defineModel('tab', { type: String, required: true })
const query = defineModel('query', { type: String, required: true })
defineEmits(['period', 'issues', 'refresh'])
</script>

<template>
  <div class="center-header">
    <nav class="center-tabs" :aria-label="tabLabel">
      <button v-for="[id, name, count] in tabs" :key="id" type="button" :aria-pressed="tab === id"
        :class="{ active: tab === id }" @click="tab = id">{{ name }} <span>{{ count }}</span></button>
    </nav>
    <div class="center-actions">
      <button class="center-icon" type="button" title="刷新列表" aria-label="刷新" :disabled="offline || refreshing"
        @click="$emit('refresh')"><WorkspaceIcon name="refresh" /></button>
      <slot />
    </div>
  </div>
  <div class="auto-toolbar">
    <div class="auto-periods" role="group" aria-label="执行周期">
      <button v-for="[id, name] in periods" :key="id" type="button" :aria-pressed="!errorsOnly && period === id"
        @click="$emit('period', id)">{{ name }}</button>
      <button class="auto-fail" type="button" :class="{ 'has-issues': issueCount > 0 }"
        :aria-pressed="errorsOnly" title="查看今日异常" @click="$emit('issues')">
        异常 <b>{{ issueCount ?? '—' }}</b>
      </button>
    </div>
    <slot name="before-search" />
    <label class="center-query">
      <WorkspaceIcon name="search" />
      <input v-model="query" type="search" :placeholder="placeholder" :aria-label="placeholder">
    </label>
  </div>
</template>

<style scoped>
.center-actions { min-width:0 }
.center-actions :deep(.center-icon) { background:white; border:1px solid var(--border); width:36px }
.center-actions :slotted(.center-icon) { display:flex; justify-content:center; gap:6px; width:74px; font-size:14px }
.auto-toolbar,.auto-periods { display:flex; align-items:center; flex-wrap:wrap; min-width:0 }
.auto-toolbar { justify-content:space-between; gap:12px; margin-bottom:20px }
.auto-periods { gap:2px; font-size:14px; background:#edf1ee; padding:2px 3px; border-radius:10px }
.auto-periods button { border:0; background:none; cursor:pointer; color:var(--muted); padding:6px 14px; border-radius:8px; white-space:nowrap }
.auto-periods button:hover { color:var(--ink); background:#edf0ed }
.auto-periods button[aria-pressed=true] { background:white; color:var(--brand-strong); font-weight:600; box-shadow:0 1px 4px #173a241c }
.auto-periods .auto-fail { display:flex; align-items:center; gap:6px; margin-left:16px; position:relative }
.auto-fail:before { content:''; position:absolute; left:-10px; height:15px; width:1px; background:var(--border) }
.auto-fail b { padding:0 6px; font-size:12px; border-radius:6px; background:#edf0ed; font-weight:500 }
.auto-periods .auto-fail.has-issues { background:var(--coral-soft); color:#ae3321 }
.auto-fail.has-issues b { background:var(--state-failed); color:white }
.auto-periods .auto-fail:hover,.auto-periods .auto-fail[aria-pressed=true] { color:#ae3321; background:var(--coral-soft); box-shadow:inset 0 0 0 1px #e8aca4 }
.auto-periods .auto-fail[aria-pressed=true] { box-shadow:inset 0 0 0 1px var(--state-failed) }
@media (min-width: 901px) and (max-height: 800px) {
  .center-header, .auto-toolbar { margin-bottom:10px }
}
@media(max-width:1240px){
  .auto-periods button { padding-inline:8px }
  .auto-toolbar .center-query { width:210px }
}
@media(max-width:900px){
  .auto-toolbar .center-query { flex:1 0 170px }
}
@media(max-width:640px){
  .auto-toolbar { margin-bottom:14px }
  .auto-periods { gap:0; font-size:13px }
  .auto-periods button { padding-inline:7px }
  .auto-periods .auto-fail { margin-left:7px; gap:3px }
  .auto-fail:before { left:-4px }
}
@media(max-width:360px){
  .auto-periods button { padding-inline:4px }
}
</style>
