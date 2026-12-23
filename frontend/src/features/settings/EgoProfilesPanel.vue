<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { offline } from '../../lib/connection.js'
import { useWorkspaceContext } from '../../workspace/context'
import { copyText } from '../localAutomations/watches'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import UiDialog from '../../components/UiDialog.vue'
import EgoAvatar from '../../components/EgoAvatar.vue'
import { egoPlatform } from './useEgoProfiles'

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
const copiedKey = ref('')
let copiedTimer

const createForm = reactive({ name: '', shop_name: '', username: '', password: '' })
const editing = ref(null)
const editForm = reactive({ name: '', shop_name: '', username: '', password: '' })
const savingEdit = ref(false)
const deleting = ref(null)
const deletingBusy = ref(false)

const platformTabs = computed(() => {
  const codes = []
  const seen = new Set()
  for (const item of egoProfiles.value) {
    const code = egoPlatform(item.name).code
    if (seen.has(code)) continue
    seen.add(code)
    codes.push(code)
  }
  return codes.length > 1 ? ['all', ...codes] : []
})

const visibleProfiles = computed(() => {
  if (platformFilter.value === 'all' || !platformTabs.value.includes(platformFilter.value)) {
    return egoProfiles.value
  }
  return egoProfiles.value.filter(item => egoPlatform(item.name).code === platformFilter.value)
})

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
  <section class="panel table-panel ego-profiles-panel" aria-label="Ego 账号">
    <header class="panel-heading">
      <div class="ego-title">
        <h2>Ego 账号</h2>
        <span class="count-pill">{{ egoProfiles.length }}</span>
      </div>
      <div class="ego-heading-actions">
        <div v-if="platformTabs.length" class="platform-filter" role="group" aria-label="按平台筛选">
          <button
            v-for="code in platformTabs"
            :key="code"
            type="button"
            :class="{ active: platformFilter === code }"
            @click="platformFilter = code"
          >{{ code === 'all' ? '全部' : code }}</button>
        </div>
        <button
          type="button"
          class="refresh-icon"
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
    </header>

    <form
      v-show="showCreate"
      id="ego-create-form"
      class="ego-create-form"
      aria-label="新增 Ego 账号"
      @submit.prevent="submitCreate"
      @keydown.esc="!savingCreate && hideCreate()"
    >
      <label class="field">
        <span>Ego 名称</span>
        <input v-model="createForm.name" type="text" maxlength="80" autocomplete="off" placeholder="例如：JD_自营" required />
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

    <div v-if="visibleProfiles.length" class="ego-list">
      <article v-for="item in visibleProfiles" :key="item.id" class="ego-row">
        <EgoAvatar :name="item.name" :size="38" />
        <div class="ego-identity">
          <strong>{{ item.name }}</strong>
          <small v-if="item.shop_name" :title="item.shop_name">{{ item.shop_name }}</small>
        </div>

        <div class="ego-creds">
          <div class="cred-col">
            <span class="cred-label">账号</span>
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
          </div>

          <div class="cred-col">
            <span class="cred-label">密码</span>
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
          </div>
        </div>

        <div class="ego-row-actions">
          <button type="button" class="row-btn" :disabled="offline" @click="openEdit(item)">编辑</button>
          <button type="button" class="row-btn danger" :disabled="offline" @click="deleting = { ...item }">删除</button>
        </div>
      </article>
    </div>
    <div v-else class="empty-state compact-empty">
      <strong>{{ egoProfilesLoading ? '正在载入…' : '暂无 Ego 账号' }}</strong>
    </div>

    <UiDialog v-if="editing" class="ego-modal" title="编辑 Ego 账号" :close-disabled="savingEdit" @close="editing = null">
      <form id="ego-edit-form" class="field-grid" @submit.prevent="submitEdit">
        <label class="field">
          <span>Ego 名称</span>
          <input v-model="editForm.name" type="text" maxlength="80" autocomplete="off" required />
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
.ego-profiles-panel > .panel-heading { min-height: 60px; padding: 14px 22px; gap: 10px; }
.ego-title, .ego-heading-actions { display: flex; align-items: center; gap: 8px; }
.ego-title h2 { font-size: 16px; font-weight: 600; color: #183326; margin: 0; }
.count-pill {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 22px; height: 22px; padding: 0 7px; border-radius: 999px;
  background: #eff4f1; color: #4d6658; font-size: 12px; font-weight: 500;
  font-variant-numeric: tabular-nums;
}
.platform-filter {
  display: inline-flex; align-items: center; padding: 2px; border-radius: 8px;
  background: #f1f5f2; border: 1px solid #e1e9e4;
}
.platform-filter button {
  border: 0; background: transparent; padding: 4px 10px; border-radius: 6px;
  font-size: 12.5px; color: var(--muted); cursor: pointer;
}
.platform-filter button.active {
  background: var(--surface); color: #183326; font-weight: 600;
  box-shadow: 0 1px 2px rgba(17, 46, 30, 0.08);
}
.refresh-icon {
  display: grid; place-items: center; width: 36px; height: 36px;
  border: 1px solid var(--border); border-radius: 8px;
  background: var(--surface); color: var(--muted); cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease, border-color 140ms ease;
}
.refresh-icon:hover:not(:disabled) { background: #f2f6f3; color: var(--ink); border-color: #c8d5cc; }
.refresh-icon:disabled { opacity: 0.45; cursor: not-allowed; }
.refresh-icon :deep(svg) { width: 16px; height: 16px; }

.ego-create-form {
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px 16px;
  padding: 18px 22px; border-bottom: 1px solid var(--border-soft); background: #f6faf7;
}
.ego-create-actions { grid-column: 1 / -1; display: flex; justify-content: flex-end; gap: 8px; padding-top: 2px; }

.ego-list { padding: 8px 12px 12px; display: grid; gap: 2px; }
.ego-row {
  display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto;
  align-items: center; gap: 10px 14px; min-height: 68px; padding: 11px 12px;
  border-radius: 12px; transition: background-color 140ms ease;
}
.ego-row:hover { background: #f5faf7; }
.ego-row + .ego-row { position: relative; }
.ego-row + .ego-row::before {
  content: ''; position: absolute; left: 12px; right: 12px; top: -1px;
  height: 1px; background: var(--border-soft); pointer-events: none;
}
.ego-row:hover::before, .ego-row:hover + .ego-row::before { opacity: 0; }

.ego-identity { display: grid; min-width: 0; gap: 2px; }
.ego-identity strong {
  color: #1c2d23; font-size: 14.5px; font-weight: 600;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.ego-identity small {
  color: var(--muted); font-size: 12.5px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}

.ego-creds {
  display: grid;
  grid-template-columns: 210px 176px;
  align-items: center;
  gap: 16px;
  margin-right: 12px;
}
.cred-col {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.cred-label {
  color: var(--muted);
  font-size: 12px;
  flex: none;
}
.cred-value {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  max-width: 100%;
  height: 28px;
  padding: 0 7px;
  margin-left: -4px;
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
  padding-left: 3px;
}

.ego-row-actions { display: flex; align-items: center; gap: 4px; }
.row-btn {
  min-width: 48px; height: 30px; padding: 0 10px; border-radius: 7px;
  border: 1px solid transparent; background: transparent;
  color: #3c5346; font-size: 13px; font-weight: 500; cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease, border-color 140ms ease;
}
.row-btn:hover:not(:disabled) { background: #eaf2ed; color: #12472a; }
.row-btn.danger { color: var(--muted); font-weight: 400; }
.row-btn.danger:hover:not(:disabled) { background: var(--coral-soft); color: #bd3b2a; border-color: #f3cbc2; }
.row-btn:disabled { opacity: 0.45; cursor: not-allowed; }

.ego-modal :deep(.ui-dialog) { width: min(520px, 100%); }
.delete-copy { margin: 0; color: var(--ink); font-size: 14px; line-height: 1.6; }

@media (max-width: 1020px) {
  .ego-row { grid-template-columns: auto minmax(0, 1fr) auto; gap: 8px 12px; }
  .ego-creds { grid-column: 2 / -1; grid-template-columns: repeat(2, minmax(0, 1fr)); margin-right: 0; }
  .ego-row-actions { grid-row: 1; grid-column: 3; }
}
@media (max-width: 600px) {
  .ego-creds { grid-template-columns: 1fr; gap: 4px; }
}
@media (max-width: 480px) {
  .ego-profiles-panel > .panel-heading { padding: 12px 16px; flex-wrap: wrap; }
  .ego-create-form { grid-template-columns: 1fr; padding: 16px; }
  .ego-list { padding: 6px 8px 10px; }
  .ego-row { padding: 10px 8px; }
}
</style>
