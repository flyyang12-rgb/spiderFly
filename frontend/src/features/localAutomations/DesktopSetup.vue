<script setup>
import { computed } from 'vue'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import { offline } from '../../lib/connection'

const props = defineProps({ mode: String, configuring: Boolean, settings: Boolean })
const emit = defineEmits(['download'])
const hint = computed(() => {
  if (props.configuring) return '请运行 SpiderFly-Yingdao.exe'
  if (props.mode === 'controller') return '本机免配置，其他电脑运行一次即可。'
  if (props.mode === 'desktop') return '换网后无法读取时，用工具修复。'
  return '登录影刀后，运行一次配置工具。'
})
</script>

<template>
  <section class="desktop-setup" :class="{ settings }" aria-label="影刀个人触发器">
    <span class="desktop-symbol"><WorkspaceIcon name="desktop"/></span>
    <strong>{{ settings ? '影刀个人触发器' : '查看本机影刀计划' }}</strong>
    <p role="status">{{ hint }}</p>
    <a class="button compact" :class="settings ? 'secondary' : 'primary'"
      :href="offline ? undefined : '/api/yingdao-lan/download'" download="SpiderFly-Yingdao.exe"
      :aria-disabled="offline" @click="!offline && emit('download')">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M12 3v12m-5-5 5 5 5-5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"/>
      </svg>{{ configuring ? '重新下载' : '下载配置工具' }}
    </a>
  </section>
</template>

<style scoped>
.desktop-setup {
  display:grid; align-items:center; grid-template-columns:auto minmax(0,1fr) auto;
  grid-template-areas:"icon name action" "icon hint action"; gap:3px 12px;
  padding:16px 22px; font-size:15px; color:var(--ink)
}
.desktop-symbol { grid-area:icon; display:grid; place-items:center; width:36px; height:36px; border-radius:10px; background:#e0f3e7; color:var(--brand-strong) }
.desktop-symbol .workspace-icon { width:21px; height:21px }
strong { grid-area:name; font-weight:600 }
p { grid-area:hint; margin:0; font-size:13px; line-height:1.5; color:#53665a }
.button { grid-area:action; text-decoration:none }
.button[aria-disabled=true] { opacity:.55; cursor:default }
.button svg { width:16px; height:16px }
.settings { padding:15px; border:1px solid #d8ebde; border-radius:12px; background:#f3faf5 }
.settings .button { color:var(--brand-strong); font-size:13px; font-weight:500; padding:0 11px; border-color:#b8d9c3 }
.settings .button:hover { background:#e6f5eb; border-color:#80bd95 }
@media(max-width:510px) {
  .desktop-setup { padding:12px; grid-template-areas:"icon name action" "hint hint hint"; gap:8px; font-size:14px }
  .desktop-symbol { width:28px; height:28px; border-radius:8px }
  .desktop-symbol .workspace-icon { width:18px; height:18px }
  .desktop-setup .button { font-size:13px; padding:0 8px }
}
@media(max-width:400px) {
  .desktop-setup { grid-template-columns:minmax(0,1fr) auto; grid-template-areas:"name action" "hint hint" }
  .desktop-symbol { display:none }
  .desktop-setup .button { font-size:12px; padding:0 7px; gap:4px; min-height:32px }
  p { font-size:12px }
}
</style>
