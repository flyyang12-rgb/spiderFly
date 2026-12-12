<script setup>
import { computed, ref, watch, onBeforeUnmount } from 'vue'
import { request } from '../../lib/api'
import { formatTime } from '../../lib/format'
import VersionFold from '../tasks/VersionFold.vue'

const props = defineProps({ appId: Number, remote: Boolean })
const data = ref(null), error = ref(''), loading = ref(false)
const stages = { create: '创建环境', install: '安装依赖', interpreter: '解释器检查', pip_check: '依赖一致性检查', requirements: '版本核对' }
const environments = computed(() => {
  // The API returns newest records first. A failed check must also supersede an older success.
  const local = (data.value?.environments || []).slice(0, 1).map(row => ({
    key: 'controller', name: '主控部署机', version: row.version_sequence, facts: row.evidence,
    stamp: row.completed_at, ready: row.status === 'ready',
  }))
  const remote = new Map()
  for (const row of data.value?.remote_environments || []) {
    const key = row.host_id ?? row.host_name
    if (remote.has(key)) continue
    remote.set(key, {
      key: 'host-' + key, name: row.host_name, version: row.version_sequence, facts: row.environment,
      stamp: row.environment?.verified_at || row.received_at, ready: row.environment?.status === 'ready',
    })
  }
  return props.remote ? [...remote.values(), ...local] : [...local, ...remote.values()]
})
let sequence = 0, controller
function reset() {
  sequence++
  controller?.abort()
  loading.value = false
  error.value = ''
  data.value = null
}
async function load(open) {
  reset()
  if (!open || !props.appId) return
  const own = sequence
  controller = new AbortController()
  loading.value = true
  try {
    const value = await request(`/apps/${props.appId}/dependency-details`, { signal: controller.signal })
    if (own === sequence) data.value = value
  } catch (cause) {
    if (own === sequence && cause.name !== 'AbortError') error.value = cause.message
  } finally {
    if (own === sequence) loading.value = false
  }
}
watch(() => props.appId, reset)
onBeforeUnmount(reset)
</script>

<template>
  <VersionFold class="dependency-details" label="依赖与环境" @update:model-value="load">
    <template #icon><path d="m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5" /></template>
    <p v-if="loading" role="status">读取中…</p>
    <p v-else-if="error" role="alert">{{ error }}</p>
    <template v-else-if="data">
      <template v-for="v in data.versions" :key="v.id">
        <details v-if="v.analysis?.requirements?.trim() || v.analysis?.exclusions?.length">
          <summary>v{{ v.sequence }} 脚本依赖</summary>
          <pre v-if="v.analysis.requirements?.trim()">{{ v.analysis.requirements }}</pre>
          <p v-for="item in v.analysis.exclusions" :key="item.id">{{ item.id }}　{{ item.reason }}</p>
        </details>
        <div v-else class="dependency-row"><span>v{{ v.sequence }} 脚本依赖</span><span>{{ v.analysis ? '仅标准库' : '暂无记录' }}</span></div>
      </template>
      <details v-for="env in environments" :key="env.key">
        <summary>
          <span>{{ env.name }}</span>
          <span class="result" :class="{ failed: !env.ready }">{{ env.ready ? (env.key === 'controller' ? '已就绪' : '已校验') : '准备失败' }}</span>
        </summary>
        <div class="env-meta">
          <span>
            <template v-if="env.version">v{{ env.version }}</template>
            <template v-if="env.facts?.python">{{ env.version ? ' · ' : '' }}Python {{ env.facts.python }}<template v-if="env.facts.bits"> · {{ env.facts.bits }} 位</template></template>
          </span>
          <time v-if="env.stamp" :datetime="env.stamp">{{ formatTime(env.stamp) }}</time>
        </div>
        <p v-if="env.facts?.error" role="alert">{{ stages[env.facts.stage] }} {{ env.facts.error }}</p>
        <pre v-if="env.facts?.packages?.length" tabindex="0" aria-label="实际安装依赖">{{ env.facts.packages.map(p => p.name + '==' + p.version).join('\n') }}</pre>
      </details>
      <p v-if="!environments.length">暂无环境记录</p>
    </template>
  </VersionFold>
</template>

<style scoped>
.dependency-row, details { border-top: 1px solid var(--border-soft); color: var(--text); }
.dependency-row, summary, .env-meta { display: flex; align-items: center; gap: 8px; min-height: 40px; }
.dependency-row { justify-content: space-between; padding-inline: 2px; }
.dependency-row span + span, p, .env-meta { color: var(--muted); }
summary { padding: 4px 2px; list-style: none; cursor: pointer; }
summary::-webkit-details-marker { display: none; }
summary::before { content: ''; width: 6px; height: 6px; flex: none; margin-right: 2px; border: solid var(--muted); border-width: 0 1.5px 1.5px 0; transform: rotate(-45deg); }
details[open] > summary::before { transform: rotate(45deg); }
summary:hover, details[open] > summary { color: var(--brand-strong); }
.result { margin-left: auto; white-space: nowrap; font-size: 12px; color: var(--brand-strong); }
.result.failed, p[role=alert] { color: #a53b29; }
.env-meta { flex-wrap: wrap; justify-content: space-between; min-height: 0; font-size: 12px; gap: 4px; }
p, pre { margin: 6px 0; }
pre { color: var(--text); border: 1px solid var(--border-soft); background: var(--surface-subtle); padding: 8px 10px; border-radius: 6px; font-size: 12px; line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere; max-height: 210px; overflow: auto; }
</style>
