<script setup>
import { ref } from 'vue'
import UiDialog from '../../components/UiDialog.vue'
import DesktopSetup from './DesktopSetup.vue'
import { post } from './watches'
import { offline } from '../../lib/connection'

defineProps({ connected:Boolean, setupMode:String, configuring:Boolean, cloudOnly:Boolean })
const https = window.location.protocol === 'https:'
const emit = defineEmits(['close','updated','expired','download'])
const key = ref(''), secret = ref(''), error = ref(''), busy = ref(false), confirm = ref(false)
async function submit(remove = false) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (remove) await post('/disconnect')
    else await post('/connect', { key:key.value, secret:secret.value })
    emit('updated')
  } catch(e) {
    if (e.status === 401) emit('expired')
    error.value = e.message
  } finally { busy.value = false; secret.value = '' }
}
</script>

<template>
  <UiDialog class="automation-settings" title="自动化设置" :close-disabled="busy" @close="emit('close')">
    <DesktopSetup v-if="setupMode && !cloudOnly" settings :mode="setupMode" :configuring="configuring" @download="emit('download')"/>
    <div class="setting-row">
      <h3><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
        <path d="M6.5 19a5 5 0 0 1-.9-9.9A7 7 0 0 1 19 10a4.5 4.5 0 0 1-.5 9Z"/>
      </svg>云触发器连接</h3>
      <small :class="{ connected }">{{ connected ? '已连接' : '未连接' }}</small>
      <a v-if="!connected" href="https://console.yingdao.com/advanced-setting/api-key" target="_blank" rel="noopener noreferrer">去影刀查看密钥 <span aria-hidden="true">↗</span></a>
    </div>
    <p v-if="connected && confirm">断开后将清除云端记录缓存，保留关注和绑定。</p>
    <form v-if="!connected" id="connect-yd" @submit.prevent="submit()">
      <label class="field"><span>Access Key ID</span><input v-model.trim="key" type="password" maxlength="512" autocomplete="off" required></label>
      <label class="field"><span>Access Key Secret</span><input v-model.trim="secret" type="password" maxlength="512" autocomplete="new-password" required></label>
      <p v-if="!https && setupMode !== 'controller'">请在主控本机或 HTTPS 页面填写。</p>
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
    <template #footer>
      <button type="button" class="button secondary" :disabled="busy" @click="confirm ? confirm=false : emit('close')">{{ confirm ? '取消' : '关闭' }}</button>
      <button v-if="connected" type="button" class="button" :class="confirm ? 'danger' : 'secondary'" :disabled="offline || busy"
        @click="confirm ? submit(true) : confirm=true">{{ confirm ? '确认断开' : '断开连接' }}</button>
      <button v-else type="submit" form="connect-yd" class="button primary" :disabled="offline || busy || !key || !secret">{{ busy ? '验证中…' : '连接影刀' }}</button>
    </template>
  </UiDialog>
</template>
<style scoped>
.automation-settings :deep(.ui-dialog) { width:min(528px,100%) }
.automation-settings :deep(.modal-body) { gap:18px }
.setting-row { display:flex; flex-wrap:wrap; align-items:center; gap:8px 10px }
.setting-row h3 { display:flex; align-items:center; gap:8px; margin:0; font-size:15px; font-weight:600; color:var(--ink) }
.setting-row svg { width:20px; height:20px; color:var(--brand-strong) }
.setting-row small { display:inline-flex; align-items:center; gap:5px; padding:2px 8px; border-radius:12px; font-size:12px; color:#5e6963; background:#f1f4f2 }
.setting-row small::before { content:''; width:6px; height:6px; background:#89978f; border-radius:50% }
.setting-row .connected { color:var(--brand-strong); background:var(--brand-soft) }
.setting-row .connected::before { background:var(--brand) }
.setting-row a { margin-left:auto; color:var(--brand-strong); font-size:13px; white-space:nowrap; text-decoration:none; text-underline-offset:3px }
.setting-row a:hover,.setting-row a:focus-visible { text-decoration:underline }
form { display:grid; gap:14px }
.field > span { color:#405046; font-size:13px }
p { color:var(--muted); font-size:13px; margin:0 }
p[role=alert]{color:#b1392b}
@media(max-width:390px) { .setting-row a { margin-left:0 } }
</style>
