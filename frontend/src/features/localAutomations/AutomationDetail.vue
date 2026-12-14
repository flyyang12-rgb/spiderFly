<script setup>
import { ref, onMounted, computed, onBeforeUnmount, watch } from 'vue'
import { request } from '../../lib/api'
import { offline } from '../../lib/connection'
import { base, runLogs, runDay, timeText, states, plainText, planLabel } from './watches'
import { rejudgeState } from './useLocalAutomations'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import HarnessIcon from './HarnessIcon.vue'

const props = defineProps({ row:Object, rejudgeBusy:String, rejudgeError:String, copying:Boolean, local:Boolean })
const emit = defineEmits(['close','edit','remove','open','rejudge','expired'])
const drawer = ref(null), checking = ref(false), removing = ref(false)
const watchItem = computed(() => props.row.watch)
const projectName = computed(() => {
  const path = watchItem.value?.project
  if (!path) return '未绑定'
  if (/^[a-z]:[\\/]*$/i.test(path)) return path
  return path.split(/[\\/]+/).filter(Boolean).at(-1) || path
})
const personal = computed(() => watchItem.value?.origin === 'personal')
const logCursor = ref(0)
const codex = computed(() => props.row.task)
const judge = computed(() => codex.value && rejudgeState(codex.value, props.rejudgeBusy))
const runs = ref([]), nextPage = ref(1), more = ref(false), busy = ref(false), failure = ref('')
const current = ref(null), logs = ref([]), logPage = ref(1), logError = ref(''), logMore = ref(false)
let sequence = 0
async function history(reset = false) {
  if (personal.value) {
    runs.value = watchItem.value.latest ? [watchItem.value.latest] : []
    if (current.value && current.value !== runs.value[0]?.job_uuid) {
      sequence++
      current.value = null
      logs.value = []
      checking.value = false
    }
    return
  }
  if (busy.value) return
  busy.value = true
  failure.value = ''
  const page = reset ? 1 : nextPage.value
  try {
    let list
    if (watchItem.value) {
      const result = await request(base + '/' + watchItem.value.id + '/history?page=' + page)
      const day = watchItem.value.day
      list = result.runs.filter(run => runDay(run) === day)
      // Cloud history is ordered by start time (or trigger time), newest first.
      more.value = result.more && runDay(result.runs.at(-1)) >= day
    } else if (props.local && codex.value.origin !== 'account') {
      const result = await request('/local-automations/codex/tasks/' + encodeURIComponent(codex.value.id) + '/runs?page=' + page)
      list = result.runs.map(run => ({ job_uuid: run.id, started: run.started_at, state: run.state.kind, label: run.state.label }))
      more.value = page * result.page_size < result.total
    } else return
    runs.value = reset ? list : [...runs.value, ...list]
    nextPage.value = page + 1
  } catch (e) {
    if (e.status === 401) emit('expired')
    failure.value = e.message
  } finally { busy.value = false }
}
function logDay(time, day) {
  const value = String(time || '').trim()
  // Cloud timestamps without an offset are Beijing wall times.
  if (/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value)) return runDay({ started: value }) || day
  const us = value.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})/)
  const iso = value.match(/^(\d{4})[-/](\d{1,2})[-/](\d{1,2})/)
  if (!us && !iso) return day
  const [year, month, date] = us ? [us[3], us[1], us[2]] : iso.slice(1)
  return [year, month.padStart(2, '0'), date.padStart(2, '0')].join('-')
}
async function readLogs(run, append = false) {
  const token = ++sequence
  if (!append && current.value === run.job_uuid) { current.value = null; checking.value = false; return }
  if (!append) { logs.value = []; logPage.value = 1; logCursor.value = 0 }
  current.value = run.job_uuid
  checking.value = true
  logError.value = ''
  logMore.value = false
  try {
    const result = await runLogs(watchItem.value.id, run.job_uuid, logPage.value, logCursor.value)
    if (token !== sequence) return
    logMore.value = result.more
    if (personal.value) {
      logs.value.push(...result.logs)
    } else {
      // Cloud pages arrive newest first, including earlier pages.
      const day = watchItem.value.day
      const lines = result.logs.filter(line => logDay(line.time, day) === day)
      logs.value.unshift(...lines.reverse())
      if (logDay(result.logs.at(-1)?.time, day) < day) logMore.value = false
    }
    logCursor.value = result.cursor || 0
    logPage.value++
  } catch (e) {
    if (e.status === 401) emit('expired')
    if (token === sequence) logError.value = e.message
  } finally { if (token === sequence) checking.value = false }
}
watch(() => [watchItem.value?.synced_at, codex.value?.latest_run?.id].join(), () => {
  if (nextPage.value <= 2) history(true)
})
onMounted(() => { drawer.value.showModal(); history() })
onBeforeUnmount(() => { sequence++; drawer.value?.close() })
</script>

<template>
  <dialog ref="drawer" class="automation-drawer" aria-labelledby="watch-title" @cancel.prevent="emit('close')" @click.self="e => { if (e.clientX < drawer.getBoundingClientRect().left) emit('close') }">
    <header><HarnessIcon :family="row.source"/><h2 id="watch-title">{{ row.name }}</h2>
      <button class="modal-close" aria-label="关闭详情" autofocus @click="emit('close')">×</button></header>
    <section>
      <div class="result"><span class="run-badge" :class="row.state.kind">{{ row.state.label }}</span>
        <span v-if="row.time">{{ timeText(row.time, true) }}</span>
        <span v-if="watchItem" class="trigger-tag" :class="{personal}">{{ row.triggerLabel }}</span><small v-if="row.state.provider">{{ row.state.provider }} 判定</small></div>
      <p v-if="row.state.hint" class="hint">{{ row.state.hint }}</p>
      <template v-if="watchItem">
        <dl>
          <dt>项目目录</dt>
          <dd class="project-name" :title="watchItem.project || undefined">
            <WorkspaceIcon v-if="watchItem.project" name="folder"/>
            <span>{{ projectName }}</span>
          </dd>
          <dt>关联数据表</dt><dd>{{ watchItem.tables.join('、') || '—' }}</dd>
          <dt>{{ personal ? '触发器' : '定时计划' }}</dt><dd><div v-for="(p,i) in watchItem.plans" :key="i">{{ planLabel(p) }}{{ p.enabled === false && row.state.label !== '已停用' ? '（已停用）' : '' }}</div>
            <span v-if="watchItem.plan_error || !watchItem.plans.length">{{ watchItem.plan_error || '暂无计划记录' }}</span></dd>
        </dl>
      </template>
      <template v-else>
        <dl><dt>项目</dt><dd>{{ row.task.projects?.map(p => p.path || p.name).join('、') || '—' }}</dd>
          <dt>执行频率</dt><dd>{{ row.task.frequency }}</dd><dt>下次运行</dt><dd>{{ timeText(row.task.next_run_at,true) }}</dd>
        </dl>
        <p v-if="rejudgeError" role="alert">{{ rejudgeError }}</p>
      </template>
      <template v-if="watchItem ? (!personal || runs.length) : (local && codex.origin !== 'account')">
        <h3>{{ personal ? '最近运行' : row.multiple ? '今日应用运行记录' : watchItem ? '今日运行记录' : '运行记录' }} <small v-if="row.failures && !personal">今日失败 {{ row.failures }} 次</small></h3>
        <p v-if="failure" role="alert">{{ failure }}</p>
        <p v-else-if="!runs.length">{{ busy ? '正在读取…' : watchItem ? '今日暂无运行记录' : '暂无运行记录' }}</p>
        <article v-for="run in runs" :key="run.job_uuid">
          <div class="record"><span>{{ timeText(run.started || run.triggered, true) }}</span>
            <span class="run-badge" :class="run.state">{{ states[run.state] || run.label || '待确认' }}</span>
            <button v-if="watchItem" class="plain" :aria-expanded="current===run.job_uuid" @click="readLogs(run)">{{ current === run.job_uuid ? '收起' : '查看日志' }}</button></div>
          <p v-if="run.reason && plainText(run.reason) !== row.state.hint">{{ plainText(run.reason) }}</p>
          <div v-if="current===run.job_uuid" class="log">
            <div v-if="run.machine && !personal">{{ plainText(run.machine) }}</div>
            <p v-if="logError" role="alert">{{ logError }}</p>
            <pre v-else>{{ logs.map(l => [l.time, l.level, plainText(l.text)].filter(Boolean).join(' ')).join('\n') || (checking ? '正在读取…' : '暂无详细日志') }}</pre>
            <button v-if="logMore" class="plain" :disabled="checking" @click="readLogs(run,true)">{{ personal ? '更多日志' : '更早日志' }}</button>
            <button v-if="run.state==='failed' && run.job_uuid !== watchItem.latest?.job_uuid" class="plain" :disabled="copying" @click="emit('open', row, run)">{{ row.link.url ? '复制并打开' : '复制异常' }}</button>
          </div>
        </article>
        <button v-if="more" class="plain" :disabled="busy" @click="history()">更早记录</button>
      </template>
    </section>
    <footer v-if="removing"><span>确认取消关注？</span>
      <button class="button secondary" @click="removing=false">返回</button>
      <button class="button secondary danger" :disabled="offline" @click="emit('remove',watchItem)">确认移除</button>
    </footer>
    <footer v-else>
      <template v-if="watchItem">
        <button v-if="!personal" class="button danger unfollow" @click="removing=true">取消关注</button>
        <button class="button secondary" @click="emit('edit',watchItem)">{{ personal ? '关联项目' : '编辑关注' }}</button>
      </template>
      <button v-else class="button secondary" :disabled="offline || judge.disabled" :title="judge.hint" @click="emit('rejudge',codex)">{{ judge.label }}</button>
      <button v-if="watchItem && row.state.kind==='failed'" class="button primary" :disabled="copying" @click="emit('open',row)">{{ row.link.url ? '复制并打开' : '复制异常' }}</button>
      <a v-else-if="row.link.url" class="button primary" :href="row.link.url" :target="row.link.external ? '_blank' : undefined" rel="noopener noreferrer">{{ watchItem ? '打开项目' : '打开原对话' }}</a>
    </footer>
  </dialog>
</template>

<style scoped>
.automation-drawer{position:fixed;inset:0 0 0 auto;margin:0;padding:0;width:min(540px,100vw);height:100dvh;max-width:100%;max-height:100dvh;border:0;color:var(--text);box-shadow:-8px 0 32px #1935220f;overflow:hidden}
.automation-drawer[open]{display:grid;grid-template-rows:auto 1fr auto;grid-template-columns:minmax(0,1fr)}
.automation-drawer::backdrop{background:#142c2040}
header, footer,.result,.record{display:flex;gap:12px;align-items:center}
header,footer{padding:18px 24px;border-bottom:1px solid var(--border)}
footer{border-top:1px solid var(--border);justify-content:flex-end;flex-wrap:wrap;gap:8px}
footer .unfollow{margin-right:auto;background:var(--surface)}
footer .danger:hover:not(:disabled){background:var(--coral-soft);border-color:#dc9686}
.project-name{display:flex;align-items:baseline;gap:6px}
.project-name svg{width:16px;height:16px;flex:none;align-self:flex-start;margin-top:2px;color:var(--muted)}
section{padding:22px 24px;min-height:0;overflow:auto;overflow-wrap:anywhere}
h2{flex:1;font-size:var(--workspace-item-title);margin:0;overflow-wrap:anywhere}
h3{font-size:var(--ui-heading);margin:24px 0 10px}
h3 small{color:#b13828;margin-left:8px}
dl{display:grid;grid-template-columns:90px 1fr;gap:12px;font-size:14px;margin:22px 0}
dt,small,.result,p{color:var(--muted)}
dd{margin:0;min-width:0}
p{font-size:14px;white-space:pre-wrap;margin:8px 0 0}
.hint{background:var(--surface-subtle);padding:12px;border-radius:8px;color:var(--ink)}
article{border-top:1px solid var(--border-soft);padding:13px 0;font-size:14px}
.plain{color:var(--brand-strong);border:none;background:none;padding:2px;cursor:pointer;font-size:14px}
.record button{margin-left:auto}
.log{margin-top:10px;padding:12px;background:var(--surface-subtle);font-size:13px;border-radius:8px}
.log button{margin:6px 10px 0 0}
pre{max-height:280px;overflow:auto;white-space:pre-wrap;word-break:break-word;font:13px/1.7 Consolas,monospace}
a{text-decoration:none}
@media(max-width:500px){header,footer,section{padding:14px}footer .button{padding-inline:8px}.record{gap:6px;flex-wrap:wrap}}
</style>
