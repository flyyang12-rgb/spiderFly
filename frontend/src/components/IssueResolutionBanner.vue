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
    const saved = await today.resolveIssue({
      source: props.entry.issueSource,
      runKey: props.entry.issueRunKey,
      note: draft.value.trim(),
      name: props.name,
    })
    if (!saved) return
    editing.value = false
    showToast('success', '已保存处理备注')
  } catch (e) {
    if (e.status !== 401) showToast('error', e.message || '保存备注失败')
  }
}

async function undo() {
  if (offline.value || busy.value) return
  try {
    const ok = await today.undoResolveIssue({
      source: props.entry.issueSource,
      runKey: props.entry.issueRunKey,
      name: props.name,
    })
    if (!ok) return
    editing.value = false
    showToast('success', '已撤销，恢复为待处理异常')
  } catch (e) {
    if (e.status !== 401) showToast('error', e.message || '撤销失败')
  }
}
</script>

<template>
  <Transition name="resolved-banner">
    <div v-if="resolved" class="issue-resolved-shell">
      <div class="issue-resolved-clip">
        <div class="issue-resolved-banner" role="status">
          <div class="resolved-row">
            <span class="resolved-check" aria-hidden="true"><WorkspaceIcon name="check" /></span>
            <div class="resolved-copy">
              <div class="resolved-headline">
                <strong>今日已处理</strong>
                <span class="resolved-meta">
                  {{ formatClock(resolved.resolved_at) }}
                  <template v-if="resolved.shared && resolved.resolved_by_name"> · {{ resolved.resolved_by_name }}</template>
                  <template v-else-if="!resolved.shared"> · 仅自己可见</template>
                </span>
              </div>
              <p v-if="!editing && resolved.note" class="resolved-note">{{ resolved.note }}</p>
            </div>
            <div v-if="!editing" class="resolved-actions">
              <button type="button" class="ribbon-btn" :disabled="offline || busy" @click="startEdit">
                {{ resolved.note ? '改备注' : '备注' }}
              </button>
              <button type="button" class="ribbon-btn undo" :disabled="offline || busy" @click="undo">
                {{ busy ? '…' : '撤销' }}
              </button>
            </div>
          </div>
          <Transition name="note-slide">
            <form v-if="editing" class="resolved-form" @submit.prevent="saveNote" @keydown.esc.stop="editing = false">
              <input v-model="draft" type="text" maxlength="120" placeholder="说明处理方式，如：已在本地补跑"
                aria-label="处理备注" :disabled="offline || busy" />
              <div class="resolved-form-actions">
                <button v-if="draft.trim() !== '已在本地补跑'" type="button" class="quick-chip" :disabled="offline || busy"
                  @click="draft = '已在本地补跑'">已在本地补跑</button>
                <button type="button" class="ribbon-btn undo" :disabled="busy" @click="editing = false">取消</button>
                <button type="submit" class="ribbon-btn save" :disabled="offline || busy">{{ busy ? '保存中…' : '保存' }}</button>
              </div>
            </form>
          </Transition>
          <span class="resolved-bar" aria-hidden="true"></span>
        </div>
      </div>
    </div>
  </Transition>
</template>

<style scoped>
.issue-resolved-shell {
  display: grid;
  grid-template-rows: 1fr;
  margin-top: 12px;
}
.issue-resolved-clip {
  min-height: 0;
  overflow: hidden;
  border-radius: 10px;
}
.issue-resolved-banner {
  position: relative;
  overflow: hidden;
  padding: 8px 12px 10px;
  border-radius: 10px;
  border: 1px solid #d5e8dc;
  background: #f5faf7;
  color: #174f32;
  font-size: 13px;
  display: grid;
  gap: 8px;
}
.resolved-row {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}
.resolved-check {
  width: 19px;
  height: 19px;
  border-radius: 50%;
  flex: none;
  display: grid;
  place-items: center;
  background: #10a352;
  color: #fff;
}
.resolved-check svg {
  width: 12px;
  height: 12px;
}
.resolved-copy {
  flex: 1;
  min-width: 0;
  display: grid;
  gap: 2px;
}
.resolved-headline {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 8px;
}
.resolved-headline strong {
  font-size: 13px;
  font-weight: 600;
  color: #175434;
}
.resolved-meta {
  font-size: 12px;
  color: #5b7867;
  font-variant-numeric: tabular-nums;
}
.resolved-note {
  margin: 0;
  font-size: 12.5px;
  color: #2f5e44;
  overflow-wrap: anywhere;
}
.resolved-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex: none;
}
.ribbon-btn {
  height: 26px;
  padding: 0 9px;
  border: 1px solid #cde2d5;
  border-radius: 7px;
  background: #fff;
  color: #1b633c;
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
  transition: background-color 140ms ease, border-color 140ms ease, color 140ms ease;
}
.ribbon-btn:hover:not(:disabled) {
  background: #eef7f1;
  border-color: #a4d2b6;
  color: #0e5830;
}
.ribbon-btn.undo {
  border-color: transparent;
  background: transparent;
  color: #627a6c;
  padding-inline: 7px;
}
.ribbon-btn.undo:hover:not(:disabled) {
  background: rgba(255, 255, 255, 0.85);
  color: #253d30;
}
.ribbon-btn.save {
  background: #10a352;
  border-color: #10a352;
  color: #fff;
}
.ribbon-btn.save:hover:not(:disabled) {
  background: #0b8a44;
  border-color: #0b8a44;
  color: #fff;
}
.ribbon-btn:disabled {
  opacity: 0.5;
  cursor: default;
}
.resolved-bar {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 2px;
  background: #10a352;
  opacity: 0.28;
  transform-origin: left center;
}
.resolved-banner-enter-active {
  transition: grid-template-rows 240ms cubic-bezier(0.22, 1, 0.36, 1),
              opacity 200ms ease,
              margin-top 240ms cubic-bezier(0.22, 1, 0.36, 1);
}
.resolved-banner-leave-active {
  transition: grid-template-rows 180ms cubic-bezier(0.4, 0, 1, 1),
              opacity 150ms ease,
              margin-top 180ms cubic-bezier(0.4, 0, 1, 1);
}
.resolved-banner-enter-from,
.resolved-banner-leave-to {
  grid-template-rows: 0fr;
  opacity: 0;
  margin-top: 0;
}
.resolved-banner-enter-active .resolved-bar {
  animation: resolved-bar-fill 420ms cubic-bezier(0.22, 1, 0.36, 1) both;
}
.resolved-banner-enter-active .resolved-check {
  animation: resolved-check-in 200ms cubic-bezier(0.22, 1, 0.36, 1) 40ms both;
}
@keyframes resolved-bar-fill {
  0% { transform: scaleX(0); opacity: 0.9; }
  70% { transform: scaleX(1); opacity: 0.85; }
  100% { transform: scaleX(1); opacity: 0.28; }
}
@keyframes resolved-check-in {
  from { opacity: 0; transform: scale(0.88); }
  to { opacity: 1; transform: scale(1); }
}
.note-slide-enter-active,
.note-slide-leave-active {
  transition: opacity 150ms ease, transform 150ms ease;
}
.note-slide-enter-from,
.note-slide-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
.resolved-form {
  display: grid;
  gap: 8px;
  padding-top: 2px;
}
.resolved-form input {
  width: 100%;
  min-width: 0;
  height: 32px;
  padding: 0 10px;
  border: 1px solid #b6d9c3;
  border-radius: 7px;
  background: #fff;
  color: var(--ink);
  font-size: 13px;
}
.resolved-form input:focus {
  outline: 2px solid #8ac7a3;
  outline-offset: 1px;
}
.resolved-form-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}
.quick-chip {
  margin-right: auto;
  height: 24px;
  padding: 0 9px;
  border: 1px solid #b6d9c3;
  border-radius: 999px;
  background: #fff;
  color: #1c613e;
  font-size: 12px;
  cursor: pointer;
}
.quick-chip:hover:not(:disabled) {
  background: #edf7f1;
  border-color: #8cc9a2;
}
@media (prefers-reduced-motion: reduce) {
  .resolved-banner-enter-active,
  .resolved-banner-leave-active,
  .note-slide-enter-active,
  .note-slide-leave-active { transition: none; }
  .resolved-banner-enter-active .resolved-bar,
  .resolved-banner-enter-active .resolved-check { animation: none; }
}
</style>
