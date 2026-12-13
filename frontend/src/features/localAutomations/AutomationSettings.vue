<script setup>
import { ref } from 'vue'
import UiDialog from '../../components/UiDialog.vue'
import { post } from './watches'
import { offline } from '../../lib/connection'

defineProps({ connected:Boolean })
const emit = defineEmits(['close','updated','expired'])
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
    <div class="setting-row"><strong>云触发器连接</strong><small>{{ connected ? '已连接' : '未连接' }}</small></div>
    <template v-if="connected">
      <p v-if="confirm">断开后将清除云端记录缓存，保留关注和绑定。</p>
      <div><button v-if="confirm" class="button secondary" :disabled="busy" @click="confirm=false">取消</button>
        <button type="button" class="button secondary" :disabled="offline || busy" @click="confirm ? submit(true) : confirm=true">{{ confirm ? '确认断开' : '断开连接' }}</button></div>
    </template>
    <form v-else id="connect-yd" @submit.prevent="submit()">
      <label class="field">Access Key ID<input v-model.trim="key" type="password" maxlength="512" autocomplete="off" required></label>
      <label class="field">Access Key Secret<input v-model.trim="secret" type="password" maxlength="512" autocomplete="new-password" required></label>
      <p class="key-help">
        <a href="https://console.yingdao.com/advanced-setting/api-key" target="_blank" rel="noopener noreferrer">去影刀查看密钥 <span aria-hidden="true">↗</span></a>
        <span>请在主控本机或 HTTPS 页面填写。</span>
      </p>
      <div><button class="button primary" :disabled="offline || busy || !key || !secret">{{ busy ? '验证中…' : '连接影刀' }}</button></div>
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
  </UiDialog>
</template>
<style scoped>
.automation-settings :deep(.ui-dialog){width:min(470px,100%)}
form {display:grid;gap:14px}
.setting-row {display:flex;align-items:center;justify-content:space-between}
p,small{color:var(--muted);font-size:var(--workspace-caption);margin:0}
.key-help {display:flex;flex-wrap:wrap;gap:4px 12px}
.key-help a {color:var(--brand-strong);white-space:nowrap;text-underline-offset:3px}
.key-help a:hover,.key-help a:focus-visible {text-decoration:underline}
p[role=alert]{color:#b1392b}
</style>
