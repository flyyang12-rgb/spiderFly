<script setup>
import { useTableInput } from '../../lib/useTableInput'
import { tableLabel } from '../../lib/format'
import { computed, ref, watch } from 'vue'
import { descriptionFields, descriptionLength, formatDescription } from '../taskCenter/taskDescription'

const props = defineProps({ form: { type: Object, required: true }, creating: Boolean, notice: String })
const length = computed(() => descriptionLength(props.form.description, props.creating))
const prefix = props.creating ? 'creating-' : 'editing-'
const fields = ref(descriptionFields(props.form.description))
const { tableInput, focusTables, blurTables } = useTableInput(computed({
  get: () => fields.value.tables, set: value => { fields.value.tables = value },
}))
const scan = computed(() => props.creating ? props.form.table_scan : undefined)
const manualOnly = computed(() => props.creating && scan.value === null && !!props.form.description.trim())
const found = computed(() => scan.value?.tables?.join('、') || '')
const candidates = computed(() => scan.value?.candidates?.join('、') || '')
// 主控可同时返回表名和用途提示，分别放回对应字段。
const notices = computed(() => (props.notice || '').split('。').filter(Boolean))
const isTableNotice = line => /^(入库目标待核实|库名已按项目)/.test(line)
const tableNotice = computed(() => notices.value.filter(isTableNotice).join('。'))
const purposeNotice = computed(() => notices.value.filter(line => !isTableNotice(line)).join('。'))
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
      <small v-if="creating && !fields.tables.trim() && !manualOnly && (!scan || found)">{{ found ? '保存时自动填入' : '留空自动识别' }}</small>
      <slot v-if="!creating" />
    </div>
    <input :id="prefix + 'tables'" v-model="tableInput" type="text" maxlength="500" :title="fields.tables"
      @focus="focusTables" @blur="blurTables"
      placeholder="多个表名用逗号分隔" @input="updateDescription">
    <small v-if="tableNotice" class="scan-note" :title="tableNotice">{{ tableNotice.startsWith('入库目标待核实') ? '表名待核实' : tableNotice }}</small>
    <small v-else-if="manualOnly" class="scan-note">当前版本需将目录、表名和说明都留空才能自动识别</small>
    <template v-else-if="creating && !fields.tables.trim()">
      <button v-if="found" type="button" class="table-suggestion" :title="found" @click="fields.tables = found; updateDescription()">填入 {{ tableLabel(found) }}</button>
      <small v-if="candidates" :title="candidates" class="scan-note">写入 {{ tableLabel(candidates) }}，请核对库名和模式名</small>
      <small v-else-if="scan?.uncertain" class="scan-note" title="仅列出已确认的写入表，可手动补充">表名待核实</small>
      <small v-else-if="scan && !found" class="scan-note">未发现写入表，可留空</small>
    </template>
  </div>
  <div class="field">
    <div class="description-heading">
      <label :for="prefix + 'description'">任务说明</label>
      <small v-if="creating && !manualOnly && !fields.purpose.trim()">留空自动生成</small>
    </div>
    <textarea :id="prefix + 'description'" v-model="fields.purpose" rows="1" maxlength="500"
      placeholder="简述任务用途" @input="updateDescription"></textarea>
    <small v-if="length > 500" class="danger-text" role="alert">目录、表名和说明合计超过 500 字，请精简 {{ length - 500 }} 字。</small>
    <small v-if="purposeNotice">{{ purposeNotice }}</small>
  </div>
  <div class="field">
    <div class="description-heading">
      <label :for="prefix + 'project'">项目目录</label>
      <small v-if="creating">选填</small>
    </div>
    <input :id="prefix + 'project'" v-model="fields.project" maxlength="500" type="text"
      placeholder="填写完整路径可在 Codex 中打开" @input="updateDescription">
  </div>
</template>

<style scoped>
.field .scan-note { color: var(--muted); overflow-wrap: anywhere; line-height: 1.5; }
.table-suggestion { justify-self: start; text-align: left; background: var(--brand-soft); border: 0; border-radius: 6px; padding: 5px 9px; font-size: var(--workspace-caption); color: var(--brand-strong); overflow-wrap: anywhere; cursor: pointer; }
.field textarea {
  field-sizing: content;
  min-width: 0;
  min-height: var(--field-height);
  max-height: 152px;
  resize: none;
  font-family: inherit;
  font-size: var(--field-input-size, var(--workspace-body));
  line-height: 22px;
  padding-block: calc((var(--field-height) - 24px) / 2);
  transition: border 140ms ease, box-shadow 140ms ease;
}
.description-heading { position: relative; display: flex; justify-content: space-between; align-items: center; gap: 6px; }
.description-heading small { color: var(--muted); font-weight: 400; font-size: var(--workspace-caption); }
</style>
