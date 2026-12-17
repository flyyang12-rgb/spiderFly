<script setup>
import { computed, ref, watch } from 'vue'
import { offline } from '../lib/connection'
import { formatClock } from '../lib/format'
import { resolutionKey } from '../lib/today'
import { useToday } from '../workspace/useToday'
import { useWorkspaceContext } from '../workspace/context'
import WorkspaceIcon from './WorkspaceIcon.vue'

const props = defineProps({
  entry: { type: Object, required: true },
  name: { type: String, default: '' },
})
const today = useToday()
const { showToast } = useWorkspaceContext()
const editing = ref(false)
const draft = ref('')

const resolved = computed(() => props.entry?.resolved || null)
const key = computed(() => resolutionKey(props.entry?.issueSource, props.entry?.issueRunKey))
const busy = computed(() => Boolean(key.value && today.resolvingKey === key.value))

watch(key, () => {
  editing.value = false
  draft.value = ''
})

function startEdit() {
  draft.value = resolved.value?.note || ''
  editing.value = true
}

async function saveNote() {
  if (offline.value || busy.value) return
  try {
    await today.resolveIssue({
      source: props.entry.issueSource,
      runKey: props.entry.issueRunKey,
      note: draft.value.trim(),
      name: props.name,
    })
    editing.value = false
    showToast('success', '已保存处理备注')
  } catch (e) {
    if (e.status !== 401) showToast('error', e.message || '保存备注失败')
  }
}

async function undo() {
  if (offline.value || busy.value) return
  try {
    await today.undoResolveIssue({
      source: props.entry.issueSource,
      runKey: props.entry.issueRunKey,
      name: props.name,
    })
    editing.value = false
    showToast('success', '已撤销，恢复为待处理异常')
  } catch (e) {
    if (e.status !== 401) showToast('error', e.message || '撤销失败')
  }
}
</script>

<template>
  <div v-if="resolved" class="issue-resolved-banner" role="status">
    <div class="resolved-head">
      <span class="resolved-title"><WorkspaceIcon name="check" />已标记为今日已处理</span>
      <span class="resolved-meta">
        {{ formatClock(resolved.resolved_at) }}
        <template v-if="resolved.shared && resolved.resolved_by_name"> · {{ resolved.resolved_by_name }} · 全员可见</template>
        <template v-else-if="resolved.shared"> · 全员可见</template>
        <template v-else> · 仅当前账号生效</template>
      </span>
    </div>
    <p v-if="!editing && resolved.note" class="resolved-note">备注：{{ resolved.note }}</p>
    <form v-if="editing" class="resolved-form" @submit.prevent="saveNote" @keydown.esc.stop="editing = false">
      <input v-model="draft" type="text" maxlength="120" placeholder="说明处理方式，如：已在本地补跑"
        aria-label="处理备注" :disabled="offline || busy" />
      <div class="resolved-form-actions">
        <button v-if="draft.trim() !== '已在本地补跑'" type="button" class="quick-chip" :disabled="offline || busy"
          @click="draft = '已在本地补跑'">已在本地补跑</button>
        <button type="button" class="text-button muted-btn" :disabled="busy" @click="editing = false">取消</button>
        <button type="submit" class="text-button" :disabled="offline || busy">{{ busy ? '保存中…' : '保存备注' }}</button>
      </div>
    </form>
    <div v-else class="resolved-actions">
      <button type="button" class="text-button" :disabled="offline || busy" @click="startEdit">
        {{ resolved.note ? '修改备注' : '添加备注' }}
      </button>
      <button type="button" class="text-button undo-btn" :disabled="offline || busy" @click="undo">
        {{ busy ? '处理中…' : '撤销已处理' }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.issue-resolved-banner {
  margin-top: 12px;
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid #cce6d5;
  background: #f2faf5;
  color: #195838;
  font-size: 13px;
  display: grid;
  gap: 8px;
}
.resolved-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 12px;
}
.resolved-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
}
.resolved-title svg {
  width: 15px;
  height: 15px;
  flex: none;
}
.resolved-meta {
  font-size: 12px;
  color: #46735a;
}
.resolved-note {
  margin: 0;
  color: #214e36;
  overflow-wrap: anywhere;
}
.resolved-actions, .resolved-form-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 14px;
}
.resolved-form {
  display: grid;
  gap: 8px;
}
.resolved-form input {
  width: 100%;
  min-width: 0;
  padding: 6px 10px;
  border: 1px solid #b6d9c3;
  border-radius: 6px;
  background: #fff;
  color: var(--ink);
  font-size: 13px;
}
.resolved-form input:focus {
  outline: 2px solid #8ac7a3;
  outline-offset: 1px;
}
.quick-chip {
  margin-right: auto;
  padding: 2px 8px;
  border: 1px solid #b6d9c3;
  border-radius: 999px;
  background: #fff;
  color: #1c613e;
  font-size: 12px;
  cursor: pointer;
}
.quick-chip:hover:not(:disabled) {
  background: #e5f5ec;
}
.resolved-actions .text-button, .resolved-form-actions .text-button {
  min-height: 24px;
  padding: 0;
  border: 0;
  background: transparent;
  color: #0b6f3d;
  font-size: 13px;
  cursor: pointer;
}
.resolved-actions .text-button:hover:not(:disabled),
.resolved-form-actions .text-button:hover:not(:disabled) {
  text-decoration: underline;
  text-underline-offset: 3px;
}
.resolved-actions .undo-btn, .resolved-form-actions .muted-btn {
  color: var(--muted);
}
</style>
