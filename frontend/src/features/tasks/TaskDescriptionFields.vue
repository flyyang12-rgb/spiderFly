<script setup>
import { useTableInput } from '../../lib/useTableInput'
import { computed, ref, watch } from 'vue'
import { descriptionFields, descriptionLength, formatDescription } from '../taskCenter/taskDescription'

const props = defineProps({ form: { type: Object, required: true }, creating: Boolean })
const length = computed(() => descriptionLength(props.form.description, props.creating))
const prefix = props.creating ? 'creating-' : 'editing-'
const fields = ref(descriptionFields(props.form.description))
const { tableInput, focusTables, blurTables } = useTableInput(computed({
  get: () => fields.value.tables, set: value => { fields.value.tables = value },
}))
// Keep an in-progress edit (including a trailing comma) until the form is replaced.
let typing = false
function updateDescription() {
  typing = true
  props.form.description = formatDescription(fields.value)
  typing = false
}
watch(() => props.form.description, text => {
  if (!typing) fields.value = descriptionFields(text)
}, { flush: 'sync' })
</script>

<template>
  <div class="field">
    <div class="description-heading">
      <label :for="prefix + 'tables'">关联数据表</label>
      <small>选填</small>
    </div>
    <input :id="prefix + 'tables'" v-model="tableInput" type="text" maxlength="500" :title="fields.tables"
      @focus="focusTables" @blur="blurTables"
      placeholder="多个表名用逗号分隔" @input="updateDescription">
  </div>
  <div class="field">
    <div class="description-heading">
      <label :for="prefix + 'project'">项目目录</label>
      <small>选填</small>
    </div>
    <input :id="prefix + 'project'" v-model="fields.project" maxlength="500" type="text"
      placeholder="填写本地项目完整路径，如 D:\项目\订单采集" @input="updateDescription">
    <small v-if="length > 500" class="danger-text" role="alert">目录和表名合计超过 500 字，请精简 {{ length - 500 }} 字。</small>
  </div>
</template>

<style scoped>
.description-heading { position: relative; display: flex; justify-content: space-between; align-items: center; gap: 6px; }
.description-heading small { color: var(--muted); font-weight: 400; font-size: var(--workspace-caption); }
</style>
