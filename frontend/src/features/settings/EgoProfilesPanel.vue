<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { offline } from '../../lib/connection.js'
import { useWorkspaceContext } from '../../workspace/context'
import { copyText } from '../localAutomations/watches'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import UiDialog from '../../components/UiDialog.vue'
import EgoAvatar from '../../components/EgoAvatar.vue'
import EgoNameHint from '../../components/EgoNameHint.vue'
import { egoPlatform } from './useEgoProfiles'

defineProps({
  toolbarTarget: { type: String, default: '#center-tools' },
})

const {
  egoProfiles,
  egoProfilesLoading,
  loadEgoProfiles,
  createEgoProfile,
  updateEgoProfile,
  deleteEgoProfile,
  loadAll,
  showToast,
} = useWorkspaceContext()

const showCreate = ref(false)
const createTrigger = ref(null)
const refreshing = ref(false)
const savingCreate = ref(false)
const platformFilter = ref('all')
const query = ref('')
const copiedKey = ref('')
let copiedTimer

const createForm = reactive({ name: '', shop_name: '', username: '', password: '' })
const editing = ref(null)
const editForm = reactive({ name: '', shop_name: '', username: '', password: '' })
const savingEdit = ref(false)
const deleting = ref(null)
const deletingBusy = ref(false)

const PLATFORM_ORDER = ['JD', 'PDD', 'WPH', 'JST', 'TM', 'TB', 'DY', 'PUB', 'EGO']

const platformOptions = computed(() => {
  const counts = new Map()
  for (const item of egoProfiles.value) {
    const code = egoPlatform(item.name).code
    counts.set(code, (counts.get(code) || 0) + 1)
  }
  const codes = [...counts.keys()].sort((a, b) => {
    const ai = PLATFORM_ORDER.indexOf(a)
    const bi = PLATFORM_ORDER.indexOf(b)
    return (ai === -1 ? 99 : ai) - (bi === -1 ? 99 : bi) || a.localeCompare(b)
  })
  return [
    { value: 'all', label: '全部', count: egoProfiles.value.length },
    ...codes.map(code => ({ value: code, label: code, count: counts.get(code) })),
  ]
})

const visibleProfiles = computed(() => {
  const validCodes = new Set(platformOptions.value.map(o => o.value))
  const activePlatform = validCodes.has(platformFilter.value) ? platformFilter.value : 'all'
  const needle = query.value.trim().toLowerCase()
  return egoProfiles.value.filter(item => {
    if (activePlatform !== 'all' && egoPlatform(item.name).code !== activePlatform) return false
    if (!needle) return true
    return [item.name, item.shop_name, item.username]
      .some(field => String(field || '').toLowerCase().includes(needle))
  })
})

const isFiltered = computed(() => platformFilter.value !== 'all' || Boolean(query.value.trim()))

function resetCreateForm() {
  Object.assign(createForm, { name: '', shop_name: '', username: '', password: '' })
}

function hideCreate() {
  showCreate.value = false
  createTrigger.value?.focus()
}

async function handleRefresh() {
  if (refreshing.value || offline.value) return
  refreshing.value = true
  try {
    await loadEgoProfiles()
  } finally {
    refreshing.value = false
  }
}

async function submitCreate() {
  if (offline.value || savingCreate.value) return
  if (!createForm.name.trim()) {
    showToast('error', '请填写 Ego 名称')
    return
  }
  savingCreate.value = true
  try {
    await createEgoProfile({
      name: createForm.name.trim(),
      shop_name: createForm.shop_name.trim(),
      username: createForm.username.trim(),
      password: createForm.password.trim(),
    })
    resetCreateForm()
    showCreate.value = false
    showToast('success', 'Ego 账号已保存')
  } catch (error) {
    showToast('error', '保存失败', error.message)
  } finally {
    savingCreate.value = false
  }
}

function openEdit(item) {
  editing.value = { ...item }
  Object.assign(editForm, {
    name: item.name || '',
    shop_name: item.shop_name || '',
    username: item.username || '',
    password: item.password || '',
  })
}

async function submitEdit() {
  if (offline.value || savingEdit.value || !editing.value) return
  if (!editForm.name.trim()) {
    showToast('error', '请填写 Ego 名称')
    return
  }
  const renamed = editForm.name.trim() !== editing.value.name
  savingEdit.value = true
  try {
    await updateEgoProfile(editing.value.id, {
      name: editForm.name.trim(),
      shop_name: editForm.shop_name.trim(),
      username: editForm.username.trim(),
      password: editForm.password.trim(),
    })
    editing.value = null
    showToast('success', 'Ego 账号已更新')
    if (renamed) void loadAll({ quiet: true, includeAdmin: false })
  } catch (error) {
    showToast('error', '更新失败', error.message)
  } finally {
    savingEdit.value = false
  }
}

async function confirmDelete() {
  if (offline.value || deletingBusy.value || !deleting.value) return
  deletingBusy.value = true
  try {
    await deleteEgoProfile(deleting.value.id)
    deleting.value = null
    showToast('success', 'Ego 账号已删除')
  } catch (error) {
    showToast('error', '删除失败', error.message)
  } finally {
    deletingBusy.value = false
  }
}

async function copyField(key, text) {
  if (!text) return
  const ok = await copyText(text)
  if (!ok) {
    showToast('error', '复制失败，请手动复制')
    return
  }
  copiedKey.value = key
  window.clearTimeout(copiedTimer)
  copiedTimer = window.setTimeout(() => { copiedKey.value = '' }, 1200)
}

onMounted(() => {
  void loadEgoProfiles({ quiet: true })
})
</script>

<template>
  <section class="view-stack ego-profiles-page" aria-label="Ego 账号">
    <Teleport :to="toolbarTarget">
      <div class="center-actions">
        <button
          type="button"
          class="center-icon"
          aria-label="刷新 Ego 账号列表"
          title="刷新"
          :disabled="offline || refreshing || egoProfilesLoading"
          @click="handleRefresh"
        >
          <WorkspaceIcon name="refresh" />
        </button>
        <button
          ref="createTrigger"
          type="button"
          class="button compact"
          :class="showCreate ? 'secondary' : 'primary'"
          :disabled="offline || savingCreate"
          :aria-expanded="showCreate"
          aria-controls="ego-create-form"
          @click="showCreate = !showCreate"
        >
          <WorkspaceIcon v-if="!showCreate" name="add" />{{ showCreate ? '收起新增' : '新增账号' }}
        </button>
      </div>
    </Teleport>

    <div class="ego-toolbar">
      <div v-if="platformOptions.length > 2" class="ego-filter-tabs" role="group" aria-label="按平台筛选">
        <button
          v-for="option in platformOptions"
          :key="option.value"
          type="button"
          :aria-pressed="platformFilter === option.value"
          @click="platformFilter = option.value"
        >
          {{ option.label }} <span>{{ option.count }}</span>
        </button>
      </div>
      <label class="ego-search">
        <WorkspaceIcon name="search" />
        <input
          v-model="query"
          type="search"
          aria-label="搜索 Ego 名称、店铺或账号"
          placeholder="搜索 Ego 名称、店铺或账号"
        />
      </label>
    </div>

    <section v-show="showCreate" class="panel ego-create-panel">
      <form
        id="ego-create-form"
        class="ego-create-form"
        aria-label="新增 Ego 账号"
        @submit.prevent="submitCreate"
        @keydown.esc="!savingCreate && hideCreate()"
      >
        <label class="field">
          <span>Ego 名称</span>
          <input v-model="createForm.name" type="text" maxlength="80" autocomplete="off" placeholder="例如：JD_自营" required />
          <EgoNameHint :names="[createForm.name]" />
        </label>
        <label class="field">
          <span>店铺全称</span>
          <input v-model="createForm.shop_name" type="text" maxlength="120" autocomplete="off" placeholder="选填" />
        </label>
        <label class="field">
          <span>登录账号</span>
          <input v-model="createForm.username" type="text" maxlength="120" autocomplete="off" placeholder="选填" />
        </label>
        <label class="field">
          <span>登录密码</span>
          <input v-model="createForm.password" type="text" maxlength="200" autocomplete="off" placeholder="选填，扫码店可留空" />
        </label>
        <div class="ego-create-actions">
          <button class="button ghost compact" type="button" :disabled="savingCreate" @click="hideCreate">取消</button>
          <button class="button primary compact" type="submit" :disabled="offline || savingCreate">{{ savingCreate ? '正在保存…' : '保存' }}</button>
        </div>
      </form>
    </section>

    <section class="panel ego-table-panel">
      <table v-if="visibleProfiles.length" class="ego-table" aria-label="Ego 账号列表">
        <thead>
          <tr class="ego-grid ego-head">
            <th scope="col">Ego 账号</th>
            <th scope="col">登录账号</th>
            <th scope="col">登录密码</th>
            <th scope="col">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in visibleProfiles" :key="item.id" class="ego-grid ego-row">
            <td class="ego-name-cell">
              <EgoAvatar :name="item.name" :size="34" />
              <div class="ego-identity">
                <strong>{{ item.name }}</strong>
                <small v-if="item.shop_name" :title="item.shop_name">{{ item.shop_name }}</small>
              </div>
            </td>

            <td class="ego-cred-cell" data-label="账号">
              <button
                v-if="item.username"
                type="button"
                class="cred-value"
                :class="{ copied: copiedKey === `u:${item.id}` }"
                :title="'点击复制账号：' + item.username"
                @click="copyField(`u:${item.id}`, item.username)"
              >
                <span class="cred-text">{{ copiedKey === `u:${item.id}` ? '已复制' : item.username }}</span>
                <svg v-if="copiedKey === `u:${item.id}`" class="cred-icon ok" viewBox="0 0 16 16" aria-hidden="true">
                  <path d="m3.5 8.5 3 3 6-6.5" />
                </svg>
                <svg v-else class="cred-icon" viewBox="0 0 16 16" aria-hidden="true">
                  <rect x="5.5" y="5.5" width="7.5" height="7.5" rx="1.5" />
                  <path d="M10.5 5.5V4a1.5 1.5 0 0 0-1.5-1.5H4A1.5 1.5 0 0 0 2.5 4v5A1.5 1.5 0 0 0 4 10.5h1.5" />
                </svg>
              </button>
              <span v-else class="cred-empty">-</span>
            </td>

            <td class="ego-cred-cell" data-label="密码">
              <button
                v-if="item.password"
                type="button"
                class="cred-value"
                :class="{ copied: copiedKey === `p:${item.id}` }"
                title="点击复制密码"
                @click="copyField(`p:${item.id}`, item.password)"
              >
                <span class="cred-text">{{ copiedKey === `p:${item.id}` ? '已复制' : item.password }}</span>
                <svg v-if="copiedKey === `p:${item.id}`" class="cred-icon ok" viewBox="0 0 16 16" aria-hidden="true">
                  <path d="m3.5 8.5 3 3 6-6.5" />
                </svg>
                <svg v-else class="cred-icon" viewBox="0 0 16 16" aria-hidden="true">
                  <rect x="5.5" y="5.5" width="7.5" height="7.5" rx="1.5" />
                  <path d="M10.5 5.5V4a1.5 1.5 0 0 0-1.5-1.5H4A1.5 1.5 0 0 0 2.5 4v5A1.5 1.5 0 0 0 4 10.5h1.5" />
                </svg>
              </button>
              <span v-else class="cred-empty">-</span>
            </td>

            <td class="ego-actions-cell">
              <button type="button" class="row-btn" :disabled="offline" @click="openEdit(item)">编辑</button>
              <button type="button" class="row-btn danger" :disabled="offline" @click="deleting = { ...item }">删除</button>
            </td>
          </tr>
        </tbody>
      </table>

      <div v-else class="empty-state compact-empty">
        <strong>{{ egoProfilesLoading ? '正在载入…' : isFiltered ? '没有匹配的 Ego 账号' : '暂无 Ego 账号' }}</strong>
      </div>

      <footer v-if="visibleProfiles.length" class="ego-footer">
        <span role="status">
          {{ isFiltered ? `匹配 ${visibleProfiles.length} / ${egoProfiles.length} 个账号` : `共 ${egoProfiles.length} 个账号` }}
        </span>
        <span class="ego-footer-hint">点击账号或密码即可复制</span>
      </footer>
    </section>

    <UiDialog v-if="editing" class="ego-modal" title="编辑 Ego 账号" :close-disabled="savingEdit" @close="editing = null">
      <form id="ego-edit-form" class="field-grid" @submit.prevent="submitEdit">
        <label class="field">
          <span>Ego 名称</span>
          <input v-model="editForm.name" type="text" maxlength="80" autocomplete="off" required />
          <EgoNameHint :names="[editForm.name]" />
        </label>
        <label class="field">
          <span>店铺全称</span>
          <input v-model="editForm.shop_name" type="text" maxlength="120" autocomplete="off" placeholder="选填" />
        </label>
        <label class="field">
          <span>登录账号</span>
          <input v-model="editForm.username" type="text" maxlength="120" autocomplete="off" placeholder="选填" />
        </label>
        <label class="field">
          <span>登录密码</span>
          <input v-model="editForm.password" type="text" maxlength="200" autocomplete="off" placeholder="选填" />
        </label>
      </form>
      <template #footer>
        <button type="button" class="button ghost" :disabled="savingEdit" @click="editing = null">取消</button>
        <button type="submit" form="ego-edit-form" class="button primary" :disabled="offline || savingEdit">
          {{ savingEdit ? '正在保存…' : '保存' }}
        </button>
      </template>
    </UiDialog>

    <UiDialog v-if="deleting" class="ego-modal" title="删除 Ego 账号" :close-disabled="deletingBusy" @close="deleting = null">
      <p class="delete-copy">
        确认删除「<strong>{{ deleting.name }}</strong>」吗？
        <span v-if="deleting.task_count">当前有 {{ deleting.task_count }} 个任务绑定此名称，删除台账不会清除任务上的名称记录。</span>
      </p>
      <template #footer>
        <button type="button" class="button ghost" :disabled="deletingBusy" @click="deleting = null">取消</button>
        <button type="button" class="button danger" :disabled="offline || deletingBusy" @click="confirmDelete">
          {{ deletingBusy ? '正在删除…' : '确认删除' }}
        </button>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.ego-profiles-page {
  gap: 14px;
}

.ego-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
}

.ego-filter-tabs {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  padding: 3px;
  border-radius: 10px;
  background: #edf2ee;
  border: 1px solid #dfe8e2;
}

.ego-filter-tabs button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 11px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease;
}

.ego-filter-tabs button span {
  font-size: 12px;
  color: #778b7f;
  font-variant-numeric: tabular-nums;
}

.ego-filter-tabs button[aria-pressed='true'] {
  background: var(--surface);
  color: #183326;
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(17, 46, 30, 0.08);
}

.ego-filter-tabs button[aria-pressed='true'] span {
  color: var(--brand-strong);
}

.ego-search {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  width: min(280px, 100%);
  height: 36px;
  padding: 0 11px;
  margin-left: auto;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: var(--surface);
  color: var(--muted);
  transition: border-color 140ms ease, box-shadow 140ms ease;
}

.ego-search:focus-within {
  border-color: var(--brand);
  box-shadow: 0 0 0 3px rgba(12, 127, 66, 0.1);
}

.ego-search :deep(svg) {
  width: 15px;
  height: 15px;
  flex: none;
}

.ego-search input {
  width: 100%;
  min-width: 0;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--ink);
  font-size: 13px;
}

.ego-create-panel {
  border-radius: 14px;
  border: 1px solid #d9e6dd;
  overflow: hidden;
}

.ego-create-form {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px 16px;
  padding: 18px 22px;
  background: #f6faf7;
}

.ego-create-actions {
  grid-column: 1 / -1;
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 2px;
}

.ego-table-panel {
  --ego-gutter: 22px;
  border-radius: 14px;
  overflow: hidden;
}

.ego-table,
.ego-table thead,
.ego-table tbody {
  display: block;
  width: 100%;
  text-align: left;
  border-spacing: 0;
}

.ego-table :is(th, td) {
  min-width: 0;
  height: auto;
  padding: 0;
  border: 0;
  background: none;
  font: inherit;
  color: inherit;
}

.ego-grid {
  display: grid;
  align-items: center;
  padding: 0 var(--ego-gutter);
  gap: 16px;
  grid-template-columns: minmax(220px, 1.55fr) minmax(170px, 1fr) minmax(150px, 0.9fr) 112px;
}

.ego-head {
  min-height: 44px;
  background: #f0f4f1;
  color: var(--muted);
  font-size: var(--workspace-caption, 12.5px);
  font-weight: 500;
}

.ego-head th:last-child {
  text-align: right;
}

.ego-row {
  min-height: 60px;
  padding-block: 10px;
  border-top: 1px solid var(--border-soft);
  transition: background-color 140ms ease;
}

.ego-row:hover {
  background: #f9fbf9;
}

.ego-name-cell {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.ego-identity {
  display: grid;
  min-width: 0;
  gap: 2px;
}

.ego-identity strong {
  color: #1c2d23;
  font-size: 14px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ego-identity small {
  color: var(--muted);
  font-size: 12.5px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ego-cred-cell {
  display: flex;
  align-items: center;
  min-width: 0;
}

.cred-value {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  max-width: 100%;
  height: 28px;
  padding: 0 8px;
  margin-left: -8px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #213529;
  font-family: Consolas, "SFMono-Regular", "Microsoft YaHei", monospace;
  font-size: 13px;
  cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease;
}

.cred-value:hover,
.cred-value:focus-visible {
  background: #e7f3eb;
  color: var(--brand-strong);
  outline: none;
}

.cred-value.copied {
  background: var(--brand-soft);
  color: var(--brand-strong);
  font-family: inherit;
  font-size: 12.5px;
  font-weight: 500;
}

.cred-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.cred-icon {
  width: 13px;
  height: 13px;
  flex: none;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.6;
  stroke-linecap: round;
  stroke-linejoin: round;
  opacity: 0;
  transition: opacity 140ms ease;
}

.ego-row:hover .cred-icon { opacity: 0.45; }
.cred-value:hover .cred-icon,
.cred-value:focus-visible .cred-icon,
.cred-icon.ok { opacity: 1; }

.cred-empty {
  color: var(--muted);
  font-size: 13px;
}

.ego-actions-cell {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 4px;
}

.row-btn {
  min-width: 46px;
  height: 30px;
  padding: 0 9px;
  border-radius: 7px;
  border: 1px solid transparent;
  background: transparent;
  color: #3c5346;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease, border-color 140ms ease;
}

.row-btn:hover:not(:disabled) { background: #eaf2ed; color: #12472a; }
.row-btn.danger { color: var(--muted); font-weight: 400; }
.row-btn.danger:hover:not(:disabled) { background: var(--coral-soft); color: #bd3b2a; border-color: #f3cbc2; }
.row-btn:disabled { opacity: 0.45; cursor: not-allowed; }

.ego-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 11px var(--ego-gutter);
  border-top: 1px solid var(--border-soft);
  color: var(--muted);
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
}

.ego-footer-hint {
  color: #87998f;
  font-size: 12px;
}

.ego-modal :deep(.ui-dialog) { width: min(520px, 100%); }
.delete-copy { margin: 0; color: var(--ink); font-size: 14px; line-height: 1.6; }

@media (max-width: 820px) {
  .ego-table-panel { --ego-gutter: 16px; }
  .ego-table thead { display: none; }
  .ego-grid {
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 8px 12px;
  }
  .ego-row:first-child { border-top: 0; }
  .ego-name-cell { grid-column: 1; }
  .ego-actions-cell { grid-column: 2; grid-row: 1; }
  .ego-cred-cell { grid-column: 1 / -1; gap: 8px; padding-left: 46px; }
  .ego-cred-cell::before {
    content: attr(data-label);
    color: var(--muted);
    font-size: 12px;
    flex: none;
  }
  .cred-value { margin-left: 0; }
}

@media (max-width: 600px) {
  .ego-search { width: 100%; margin-left: 0; }
  .ego-create-form { grid-template-columns: 1fr; padding: 16px; }
  .ego-footer-hint { display: none; }
}
</style>
