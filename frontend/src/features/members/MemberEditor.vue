<script setup>
import { offline } from '../../lib/connection.js'
import UiSelect from '../../components/UiSelect.vue'
import { useWorkspaceContext } from '../../workspace/context'

const { closeUserEditor, editingUser, me, saveUser, savingUser, userEditForm } = useWorkspaceContext()
</script>

<template>
  <div class="modal-layer" @mousedown.self="closeUserEditor">
    <section class="modal password-modal" role="dialog" aria-modal="true" aria-label="编辑成员">
      <header>
        <div>
          <h2>编辑成员</h2>
        </div>
        <button
          type="button"
          class="modal-close"
          aria-label="关闭"
          :disabled="savingUser"
          @click="closeUserEditor"
        >
          ×
        </button>
      </header>
      <form @submit.prevent="!offline && saveUser()">
        <div class="modal-body">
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
        </div>
        <footer>
          <button type="button" class="button ghost" :disabled="savingUser" @click="closeUserEditor">
            取消</button
          ><button type="submit" class="button primary" :disabled="offline || savingUser">
            {{ savingUser ? '正在保存…' : '保存' }}
          </button>
        </footer>
      </form>
    </section>
  </div>
</template>

<style scoped>
.member-self-hint { margin: 0; color: var(--muted, #757a75); font-size: 12px; line-height: 1.7; }
</style>
