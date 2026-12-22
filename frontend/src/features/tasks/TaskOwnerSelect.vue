<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import UiSelect from '../../components/UiSelect.vue'
import { request } from '../../lib/api'
import { useWorkspaceContext } from '../../workspace/context'

const props = defineProps({ transfer: Boolean, ownerName: String, exclude: Number, disabled: Boolean, busy: Boolean })
const value = defineModel({ type: String, default: '' })
const { me, handleSessionExpired } = useWorkspaceContext()
const users = ref([])
const loading = ref(true)
const failed = ref(false)
const controller = new AbortController()

async function load() {
  loading.value = true
  failed.value = false
  try {
    users.value = (await request('/users', { signal: controller.signal })).filter(user => user.active)
  } catch (error) {
    if (error.status === 401) handleSessionExpired()
    else if (error.name !== 'AbortError') failed.value = true
  } finally {
    loading.value = false
  }
}
onMounted(load)
onBeforeUnmount(() => controller.abort())

const options = computed(() => {
  const names = new Map()
  for (const user of users.value) names.set(user.display_name, (names.get(user.display_name) || 0) + 1)
  const list = users.value.filter(user => user.id !== props.exclude).map(user => {
    const self = user.id === me.value?.id
    const duplicate = names.get(user.display_name) > 1
    const label = duplicate ? user.display_name + ' · ' + user.username : user.display_name
    return { value: self && !props.transfer ? '' : String(user.id), label: label + (self ? '（我）' : '') }
  })
  if (!props.transfer && !list.some(item => item.value === '')) {
    list.unshift({ value: '', label: (me.value?.display_name || '本人') + '（我）' })
  }
  return list
})
</script>

<template>
  <button v-if="failed && !transfer" class="text-button" type="button" :disabled="disabled" @click="load">成员加载失败，重试</button>
  <UiSelect v-else :key="exclude" v-model="value" :label="transfer ? (exclude ? '转交负责人，当前为' + ownerName : '分配负责人，待分配') : '负责人'"
    :aria-busy="busy || undefined"
    :options="options" :confirm-text="transfer ? (exclude ? '确认转交' : '确认分配') : undefined"
    :search-placeholder="options.length > 8 ? '搜索成员' : ''"
    :placeholder="loading ? '加载中…' : '请选择负责人'"
    :disabled="disabled || busy || (!transfer && (loading || !options.length))">
    <template v-if="transfer" #trigger>
      <span class="owner-name" :title="ownerName">{{ ownerName }}</span>
      <svg class="owner-caret" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor"
        stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path v-if="busy" d="M13 8a5 5 0 1 1-5-5" />
        <path v-else d="m4 6 4 4 4-4" />
      </svg>
    </template>
    <template #empty>
      <button v-if="failed" type="button" class="text-button" @click="load">加载失败，点击重试</button>
      <span v-else role="status">{{ loading ? '正在加载成员…' : options.length ? '没有匹配的成员' : '暂无其他可选成员' }}</span>
    </template>
  </UiSelect>
</template>

<style scoped>
.owner-name { max-width:18em }
.owner-caret { flex:none; opacity:.7 }
[aria-expanded="true"] .owner-caret { transform:rotate(180deg) }
@media (prefers-reduced-motion:no-preference) {
  .owner-caret { transition:transform 140ms ease }
  [aria-busy="true"] .owner-caret { animation:submitting .8s linear infinite }
}
@keyframes submitting { to { transform:rotate(360deg) } }
</style>
