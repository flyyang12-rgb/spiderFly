<script setup>
import { offline } from '../../lib/connection.js'
import UiDialog from '../../components/UiDialog.vue'
import UiSelect from '../../components/UiSelect.vue'
import { useWorkspaceContext } from '../../workspace/context'

const { closeUserEditor, editingUser, me, saveUser, savingUser, userEditForm } = useWorkspaceContext()
</script>

<template>
  <UiDialog class="member-edit-dialog" title="编辑成员" :close-disabled="savingUser" @close="closeUserEditor">
    <form id="member-edit-form" class="member-edit-form" @submit.prevent="!offline && saveUser()">
      <div class="field-grid">
        <label class="field"
          ><span>登录账号</span
          ><input v-model="userEditForm.username" required maxlength="50" autocomplete="off"
        /></label>
        <label class="field"
          ><span>显示名称</span><input v-model="userEditForm.display_name" required maxlength="100"
        /></label>
        <label class="field"
          ><span>角色</span
          ><UiSelect v-model="userEditForm.role" label="角色" :disabled="editingUser.id === me.id" :options="[...(editingUser.role === 'super_admin' ? [{value:'super_admin',label:'超级管理员'}] : []),{value:'admin',label:'管理员'},{value:'operator',label:'普通成员'}]" /></label
        >
        <label class="field"
          ><span>账号状态</span
          ><UiSelect v-model="userEditForm.active" label="账号状态" :disabled="editingUser.id === me.id" :options="[{value:true,label:'启用'},{value:false,label:'停用'}]" /></label
        >
      </div>
      <template v-if="editingUser.id !== me.id">
        <label class="field"
          ><span>重置密码</span
          ><input
            v-model="userEditForm.password"
            type="password"
            minlength="6"
            maxlength="200"
            autocomplete="new-password"
          /><small>至少 6 个字符，留空保留原密码</small></label
        >
        <label class="field"
          ><span>确认密码</span
          ><input
            v-model="userEditForm.confirm_password"
            type="password"
            maxlength="200"
            autocomplete="new-password"
            placeholder="重置密码时再次输入"
        /></label>
      </template>
      <p v-else class="member-self-hint">当前账号不能降权、停用或删除。密码请在账户菜单修改。</p>
    </form>
    <template #footer>
      <button type="button" class="button ghost" :disabled="savingUser" @click="closeUserEditor">取消</button>
      <button type="submit" form="member-edit-form" class="button primary" :disabled="offline || savingUser">
        {{ savingUser ? '正在保存…' : '保存' }}
      </button>
    </template>
  </UiDialog>
</template>

<style scoped>
.member-edit-dialog :deep(.ui-dialog) { width: min(520px, 100%); }
.member-edit-form { display: grid; gap: 16px; }
.member-self-hint { margin: 0; color: var(--muted, #757a75); font-size: 12.5px; line-height: 1.7; }
</style>
