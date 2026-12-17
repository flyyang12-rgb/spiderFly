<script setup>
import { offline } from '../../lib/connection.js'
import UiSelect from '../../components/UiSelect.vue'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import { ref } from 'vue'
import { useWorkspaceContext } from '../../workspace/context'

const {
  createUser,
  creatingUser,
  deletingUser,
  isSuperAdmin,
  me,
  openUserEditor,
  refreshMembers,
  roleLabel,
  showToast,
  userForm,
  users,
} = useWorkspaceContext()
const showCreate = ref(false)
const createTrigger = ref(null)
const refreshing = ref(false)
function hideCreate() {
  showCreate.value = false
  createTrigger.value?.focus()
}
async function handleRefresh() {
  if (refreshing.value || offline.value) return
  refreshing.value = true
  try { await refreshMembers() }
  catch (error) { showToast('error', '刷新失败', error.message) }
  finally { refreshing.value = false }
}
</script>

<template>
  <section class="panel table-panel members-panel">
    <header class="panel-heading">
      <div class="members-title">
        <h2>团队成员</h2>
        <span class="count-pill">{{ users.length }}</span>
      </div>
      <div class="members-heading-actions">
        <button type="button" class="refresh-icon" aria-label="刷新成员列表" title="刷新" @click="handleRefresh" :disabled="offline || refreshing">
          <WorkspaceIcon name="refresh" />
        </button>
        <button v-if="isSuperAdmin" ref="createTrigger" type="button" class="button compact" :class="showCreate ? 'secondary' : 'primary'" :disabled="offline || creatingUser" :aria-expanded="showCreate" aria-controls="member-create-form" @click="showCreate = !showCreate">
          <WorkspaceIcon v-if="!showCreate" name="add" />{{ showCreate ? '收起新建' : '新建成员' }}
        </button>
      </div>
    </header>
    <form v-if="isSuperAdmin" v-show="showCreate" id="member-create-form" class="member-create-form" aria-label="新建成员" @submit.prevent="!offline && createUser()" @keydown.esc="!creatingUser && hideCreate()">
      <label class="field"
        ><span>登录账号</span
        ><input
          v-model="userForm.username"
          type="text"
          autocomplete="off"
          maxlength="50"
          placeholder="例如：zhangsan"
      /></label>
      <label class="field"
        ><span>显示名称</span
        ><input v-model="userForm.display_name" type="text" maxlength="100" placeholder="例如：张三"
      /></label>
      <label class="field"
        ><span>角色</span
        ><UiSelect v-model="userForm.role" label="角色" :options="[{value:'operator',label:'普通成员'},{value:'admin',label:'管理员'}]" /></label
      >
      <label class="field"
        ><span>初始密码</span
        ><input
          v-model="userForm.password"
          type="password"
          minlength="6"
          autocomplete="new-password"
          placeholder="至少 6 个字符"
      /></label>
      <div class="member-create-actions"><button class="button ghost compact" type="button" :disabled="creatingUser" @click="hideCreate">取消</button><button class="button primary compact" type="submit" :disabled="offline || creatingUser">{{ creatingUser ? '正在创建…' : '创建成员' }}</button></div>
    </form>
    <div v-if="users.length" class="members-list">
      <article v-for="user in users" :key="user.id" class="member-row" :class="{ inactive: !user.active }">
        <span class="avatar member-avatar" :class="user.role" aria-hidden="true">{{ (user.display_name || user.username).slice(0, 1) }}</span>
        <div class="member-identity">
          <div class="member-name-line">
            <strong>{{ user.display_name || user.username }}</strong>
            <span v-if="user.id === me.id" class="self-tag">当前</span>
          </div>
          <small>@{{ user.username }}</small>
        </div>
        <div class="member-meta">
          <span class="role-pill" :class="user.role">{{ roleLabel(user.role) }}</span>
          <span class="member-state" :class="user.active ? 'active' : 'disabled'">
            <i></i>{{ user.active ? '正常' : '已停用' }}
          </span>
        </div>
        <div v-if="isSuperAdmin" class="member-row-actions">
          <button
            type="button"
            class="row-btn"
            @click="openUserEditor(user)"
            :disabled="offline">
            编辑
          </button>
          <button
            v-if="user.id !== me.id"
            type="button"
            class="row-btn danger"
            @click="deletingUser = { ...user }"
            :disabled="offline">
            删除
          </button>
          <span v-else class="action-placeholder" aria-hidden="true"></span>
        </div>
      </article>
    </div>
    <div v-else class="empty-state compact-empty"><strong>暂无成员</strong></div>
  </section>
</template>

<style scoped>
.members-panel > .panel-heading { min-height: 60px; padding: 14px 22px; }
.members-title, .members-heading-actions { display: flex; align-items: center; gap: 8px; }
.members-title h2 { font-size: 16px; font-weight: 600; color: #183326; }
.count-pill {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 22px; height: 22px; padding: 0 7px; border-radius: 999px;
  background: #eff4f1; color: #4d6658; font-size: 12px; font-weight: 500;
  font-variant-numeric: tabular-nums;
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
.member-create-form {
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px 16px;
  padding: 18px 22px; border-bottom: 1px solid var(--border-soft);
  background: #f6faf7;
}
.member-create-actions { grid-column: 1 / -1; display: flex; justify-content: flex-end; gap: 8px; padding-top: 2px; }
.members-list { padding: 8px 12px 12px; display: grid; gap: 2px; }
.member-row {
  display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto;
  align-items: center; gap: 10px 12px; min-height: 68px; padding: 11px 12px;
  border-radius: 12px; transition: background-color 140ms ease;
}
.member-row:hover { background: #f5faf7; }
.member-row + .member-row { position: relative; }
.member-row + .member-row::before {
  content: ''; position: absolute; left: 12px; right: 12px; top: -1px;
  height: 1px; background: var(--border-soft); pointer-events: none;
}
.member-row:hover::before, .member-row:hover + .member-row::before { opacity: 0; }
.member-row.inactive { opacity: 0.72; }
.member-avatar {
  width: 38px; height: 38px; font-size: 14px; font-weight: 600;
  border: 1px solid rgba(5, 131, 71, 0.14);
}
.member-avatar.super_admin {
  background: linear-gradient(135deg, #dff5e7 0%, #ccefd9 100%);
  color: #056e39; border-color: rgba(5, 110, 57, 0.2);
}
.member-avatar.admin {
  background: #ebf5ef; color: #1d6f45;
}
.member-avatar.operator {
  background: #f0f3f2; color: #53645b; border-color: #dfe6e2;
}
.member-identity { display: grid; min-width: 0; gap: 2px; }
.member-name-line { display: flex; align-items: center; gap: 7px; min-width: 0; }
.member-identity strong {
  color: #1c2d23; font-size: 14.5px; font-weight: 600;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.self-tag {
  flex: none; padding: 1px 6px; border-radius: 999px;
  background: #eef4f0; border: 1px solid #d7e5dc;
  color: #3c644f; font-size: 11px; font-weight: 500; line-height: 16px;
}
.member-identity small {
  color: var(--muted); font-size: 12.5px; font-family: Consolas, monospace;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.member-meta { display: inline-grid; grid-template-columns: 84px 58px; align-items: center; gap: 10px; }
.role-pill {
  display: inline-flex; align-items: center; justify-content: center;
  justify-self: start; padding: 2px 9px; border-radius: 999px;
  font-size: 12px; font-weight: 500; line-height: 18px; white-space: nowrap;
}
.role-pill.super_admin { background: #e3f5ea; color: #066e39; border: 1px solid #bee4cd; }
.role-pill.admin { background: #eff7f2; color: #246f48; border: 1px solid #d5eadc; }
.role-pill.operator { background: #f2f4f3; color: #5e6d64; border: 1px solid #e1e6e3; }
.member-state {
  display: inline-flex; align-items: center; gap: 5px;
  font-size: 12.5px; color: #4f6458; white-space: nowrap;
}
.member-state i { width: 6px; height: 6px; border-radius: 50%; flex: none; background: #10a352; }
.member-state.disabled { color: var(--muted); }
.member-state.disabled i { background: #a8b5ae; }
.member-row-actions { display: flex; align-items: center; gap: 4px; }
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
.action-placeholder { display: inline-block; width: 48px; }
@media (max-width: 700px) {
  .member-row { grid-template-columns: auto minmax(0, 1fr) auto; gap: 8px 12px; }
  .member-meta { grid-column: 2 / -1; grid-template-columns: auto auto; justify-content: start; }
  .member-row-actions { grid-row: 1; grid-column: 3; }
  .action-placeholder { display: none; }
}
@media (max-width: 480px) {
  .members-panel > .panel-heading { padding: 12px 16px; flex-wrap: wrap; }
  .member-create-form { grid-template-columns: 1fr; padding: 16px; }
  .members-list { padding: 6px 8px 10px; }
  .member-row { padding: 10px 8px; }
}
</style>
