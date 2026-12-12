<script setup>
import { controllerFetch, offline } from './lib/connection.js'
import { useVisibleInterval } from './lib/useVisibleTimer.js'
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { updateContext, repairFor } from './lib/versionUpdates'
import DependencyFields from './features/apps/DependencyFields.vue'
import ProgramPanel from './features/tasks/ProgramPanel.vue'
import VersionFold from './features/tasks/VersionFold.vue'
import DependencyDetails from './features/apps/DependencyDetails.vue'
import { formatTime } from './lib/format.js'

const props=defineProps({taskId:{type:Number,required:true}, filename:String, appId:Number, remote:Boolean})
const emit=defineEmits(['activated'])
const state=ref(null), error=ref(''), busy=ref(false), uploadFile=ref(null), requirements=ref(''), evidence=ref(''), showUpload=ref(false), detail=ref(null)
const names={request:'原始要求',summary:'用途',input:'输入',urls:'站点',scope:'范围',quantity:'数量',fields:'字段',filters:'筛选',sort:'排序',concurrency:'并发',output:'输出',acceptance:'验收'}
const origins={user:'用户要求',inferred:'从代码推断',unspecified:'未说明'}
const labels={candidate:'未运行，等待确认',pending:'等待验证',testing:'正在验证',repairing:'正在修复',conflict:'需要确认差异',ready:'验证通过，等待确认',activated:'已启用',failed:'更新失败',cancelled:'已取消',interrupted:'已中断'}
const latestUpdate=computed(()=>state.value?.updates?.[0])
const activeVersion=computed(()=>state.value?.versions.find(v=>v.id===state.value.active_version_id))
const updateNotice=computed(()=>state.value && !['activated','cancelled'].includes(latestUpdate.value?.status) ? updateContext(state.value,latestUpdate.value) : null)
const uploadNotice=ref(''), loadError=ref('')
const pendingConfirmation = computed(() => ['candidate', 'ready'].includes(latestUpdate.value?.status))
const dependencyDecisions=ref([]), dependencyStatus=ref('idle')
let alive=true
async function api(path,options={}) {
 const r=await controllerFetch('/api/task-versions'+path,{credentials:'include',...options});const value=await r.json()
 if(!r.ok)throw new Error(typeof value.detail==='string'?value.detail:'版本请求失败')
 return value
}
async function load(){try{const value=await api('/tasks/'+props.taskId);if(alive){state.value=value;loadError.value=''}}catch(e){if(alive)loadError.value=e.message}}
function openUpload(){requirements.value=state.value?.versions.find(v=>v.id===state.value.active_version_id)?.requirements||'';showUpload.value=!showUpload.value}
async function upload(){
 if(!uploadFile.value||dependencyStatus.value!=='ready')return
 busy.value=true;error.value=''
 try{const form=new FormData();form.append('script',uploadFile.value);form.append('requirements',requirements.value);form.append('dependency_decisions',JSON.stringify(dependencyDecisions.value));form.append('evidence',evidence.value);form.append('base_version_id',state.value.active_version_id)
 const result=await api('/tasks/'+props.taskId+'/upload',{method:'POST',body:form});uploadNotice.value=`v${result.version} 已保存，待确认启用。尚未试运行。`;showUpload.value=false;uploadFile.value=null;evidence.value='';await load()
 }catch(e){error.value=e.message}finally{busy.value=false}
}
async function action(path){busy.value=true;error.value='';uploadNotice.value='';try{await api(path,{method:'POST'});if(path.endsWith('/activate'))emit('activated');await load()}catch(e){error.value=e.message}finally{busy.value=false}}
async function rollback(id){busy.value=true;error.value='';uploadNotice.value='';try{const r=await controllerFetch(`/api/maintenance/tasks/${props.taskId}/rollback/${id}`,{method:'POST',credentials:'include'});const v=await r.json();if(!r.ok)throw new Error(v.detail||'启用失败');emit('activated');await load()}catch(e){error.value=e.message}finally{busy.value=false}}
async function activate(id){await action(`/updates/${id}/activate`)}
async function dismiss(id){await action(`/updates/${id}/stop`)}
function formatted(value){return value==null?'未说明':typeof value==='object'?JSON.stringify(value):String(value)}
function versionState(version){
 if(version.id===state.value?.active_version_id)return {label:'使用中',tone:'current'}
 if(['candidate','ready'].includes(version.update_status))return {label:'待确认',tone:'pending'}
 if(repairFor(state.value,version))return {label:'验证未通过',tone:'failed'}
 if(version.approved)return {label:'可切换',tone:'approved'}
 return {label:'未启用',tone:'draft'}
}
function versionBase(version){
 if(!version.base_version_id)return '原始版本'
 const base=state.value?.versions.find(item=>item.id===version.base_version_id)
 return base?`v${base.sequence}`:'历史版本'
}
function specRows(source){
 let spec
 try{spec=typeof source==='string'?JSON.parse(source):source}catch{return []}
 if(!spec||typeof spec!=='object')return []
 return Object.entries(spec).filter(([,item])=>item?.value!==null&&item?.value!==undefined&&item?.value!=='').map(([key,item])=>({key,label:names[key]||key,value:formatted(item.value),origin:origins[item.origin]||item.origin||'未说明'}))
}
function requirementRows(version){return specRows(version.spec)}
onMounted(load)
useVisibleInterval(load, 2500)
onBeforeUnmount(()=>{alive=false})
</script>
<template>
 <ProgramPanel class="task-versions" :filename="filename" :version="activeVersion?.sequence"
   :action="state ? (showUpload ? '收起更新' : '更新脚本') : ''" :expanded="showUpload" :disabled="busy || offline" @action="openUpload">
  <template #state>{{ loadError ? '暂不可用' : '读取中…' }}</template>
  <p v-if="loadError" class="version-message" role="alert">{{ loadError }}</p>
  <p v-if="error" class="version-message" role="alert">{{ error }}</p>
  <template v-if="state">
  <p v-if="uploadNotice && !latestUpdate" class="version-update-notice" role="status">{{uploadNotice}}</p>
  <div v-if="updateNotice" class="version-update-notice" :class="{ 'needs-attention': updateNotice.repaired || ['repairing','failed','ready'].includes(latestUpdate.status) }" role="status">
   <strong v-if="latestUpdate.status === 'candidate' && !updateNotice.repaired">v{{ latestUpdate.sequence }} 待确认，尚未运行</strong>
   <strong v-else>{{ updateNotice.title }}</strong>
   <div v-if="pendingConfirmation" class="version-notice-actions"><button class="button secondary compact" :disabled="offline || busy" @click="activate(latestUpdate.id)">确认使用 v{{latestUpdate.sequence}}</button><button class="button ghost compact" :disabled="offline || busy" @click="dismiss(latestUpdate.id)">暂不使用</button></div>
   <details v-if="(updateNotice.repaired || ['repairing','failed'].includes(latestUpdate.status)) && updateNotice.originalLog"><summary>查看上传版本的验证信息</summary><pre>{{updateNotice.originalLog}}</pre></details>
  </div>
    <form v-if="showUpload" @submit.prevent="!offline && upload()" class="version-upload">
     <div class="version-upload-grid">
      <label class="version-file-picker" :class="{ selected: uploadFile }">
       <input type="file" accept=".py" aria-label="上传 Python 脚本" :disabled="busy" required @change="uploadFile=$event.target.files[0]">
       <span>{{ uploadFile?.name || 'Python 脚本 (.py)' }}</span>
       <b>{{uploadFile?'更换':'选择文件'}}</b>
      </label>
      <label>修改说明（可选）<input v-model="evidence" placeholder="例如：修正翻页逻辑"></label>
      <DependencyFields class="upload-requirements" :script="uploadFile" v-model:requirements="requirements" v-model="dependencyDecisions" :task-id="taskId" :target="state.target_host_id" :disabled="busy" @state="dependencyStatus=$event.status" />
     </div>
     <div class="version-upload-actions"><button type="button" class="button ghost compact" :disabled="busy" @click="showUpload=false">取消上传</button><button class="button primary compact" :disabled="offline || (busy||dependencyStatus!=='ready')">{{busy?'正在保存…':'保存候选版本'}}</button></div>
    </form>
   <VersionFold class="version-section" label="历史版本" :count="state.versions.length">
    <div class="version-list">
     <article class="version-card" :class="`is-${versionState(v).tone}`" v-for="v in state.versions" :key="v.id">
      <div class="version-card-main">
       <div class="version-identity">
        <strong>v{{v.sequence}}</strong>
        <span class="version-badge" :class="`is-${versionState(v).tone}`">{{versionState(v).label}}</span>
        <span v-if="v.origin==='repair'||v.kind==='repair'" class="version-badge">自动修复</span>
        <span v-else-if="v.origin==='manual_candidate'||v.kind==='manual_candidate'||v.origin==='upload'||v.kind==='upload'" class="version-badge">手动上传</span>
        <span v-else-if="v.origin==='ai_candidate'||v.kind==='ai_candidate'" class="version-badge">AI 建议</span>
        <span v-else-if="v.origin==='rollback'||v.kind==='rollback'" class="version-badge">回退</span>
       </div>
       <time v-if="v.created_at" :datetime="v.created_at">{{ formatTime(v.created_at) }}</time>
       <p v-if="repairFor(state,v)" class="version-lineage">验证未通过，已生成修复版 v{{repairFor(state,v).sequence}}</p>
       <p v-else-if="v.origin==='repair'" class="version-lineage">由 {{versionBase(v)}} 自动修复生成</p>
      </div>
      <div class="version-actions">
       <a class="version-action" :href="`/api/task-versions/versions/${v.id}/download`"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4" /></svg>下载 PY</a>
       <button type="button" class="version-action" :aria-expanded="detail===v.id" @click="detail=detail===v.id?null:v.id">{{detail===v.id?'收起':'详情'}}</button>
       <template v-if="['candidate','ready'].includes(v.update_status) && v.update_id">
        <template v-if="v.update_id !== latestUpdate?.id"><button type="button" class="version-action" :disabled="offline || busy" @click="dismiss(v.update_id)">暂不使用</button><button type="button" class="version-action activate" :disabled="offline || busy" @click="activate(v.update_id)">确认使用</button></template>
       </template>
       <button type="button" class="version-action rollback" v-else-if="v.approved&&v.id!==state.active_version_id" :disabled="offline || busy" @click="rollback(v.id)">启用此版本</button>
      </div>
      <div class="version-detail" v-if="detail===v.id">
       <p v-if="v.base_version_id">基于 {{ versionBase(v) }}</p>
       <div v-if="requirementRows(v).length" class="version-requirements"><article v-for="item in requirementRows(v)" :key="item.key"><span>{{item.label}}</span><strong>{{item.value}}</strong><small>{{item.origin}}</small></article></div>
       <div v-else-if="!v.base_version_id" class="version-empty-requirements">暂无任务要求</div>
      </div>
     </article>
    </div>
   </VersionFold>
   <VersionFold v-if="state.updates.length" label="更新记录" :count="state.updates.length">
    <template #icon><path d="M5 3h14v18H5zM9 8h6m-6 4h6m-6 4h3" /></template>
   <article v-for="item in state.updates" :key="item.id">
    <p>{{item.note || labels[item.status]}}</p>
    <template v-if="item.status==='conflict'"><button class="button ghost" :disabled="offline || busy" @click="action(`/updates/${item.id}/resolve`)">按新代码同步要求</button><button class="button ghost" @click="action(`/updates/${item.id}/stop`)" :disabled="offline">保留原要求</button></template>
    <button v-if="['pending','testing','repairing'].includes(item.status)" class="button ghost" @click="action(`/updates/${item.id}/stop`)" :disabled="offline">停止本次更新</button>
    <details v-if="item.log"><summary>运行日志</summary><pre>{{item.log}}</pre></details>
   </article>
   </VersionFold>
   <VersionFold v-if="state.deliveries?.length" label="群通知记录" :count="state.deliveries.length">
    <template #icon><path d="M6 9a6 6 0 0 1 12 0c0 5 2 6 3 8H3c1-2 3-3 3-8M10 21h4" /></template>
    <p v-for="item in state.deliveries" :key="item.event_key">{{ item.note || item.status }}</p>
   </VersionFold>
  </template>
  <DependencyDetails :app-id="appId" :remote="remote" />
 </ProgramPanel>
</template>
<style scoped>
.version-update-notice, .version-upload { margin: 0; padding: 14px 16px; border-top: 1px solid var(--border-soft); }
.version-update-notice { background: #f5faf7; }
.version-update-notice.needs-attention { background: #fffaf1; }
.version-update-notice strong { font-weight: 500; }
.version-update-notice details, .version-notice-actions { margin-top: 8px; }
.version-update-notice summary { cursor: pointer; }
pre { max-height: 220px; overflow: auto; white-space: pre-wrap; font-size: 12px; }
.version-notice-actions, .version-upload-actions, .version-actions, .version-identity { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.version-upload, .version-upload-grid { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; }
.version-upload label { display: grid; gap: 6px; min-width: 0; }
.version-upload input:not([type="file"]) { min-width: 0; width: 100%; padding: 8px 10px; border: 1px solid var(--border); border-radius: 8px; font: inherit; }
.version-file-picker {
  position: relative; grid-template-columns: minmax(0, 1fr) auto; align-items: center; min-height: 46px;
  padding: 10px 12px; border: 1px dashed #bacfc1; border-radius: 8px; background: var(--surface-subtle);
}
.version-file-picker:hover, .version-file-picker:focus-within, .version-upload input:focus-visible { border-color: var(--brand); outline: 2px solid #00913926; }
.version-file-picker.selected { border-style: solid; }
.version-file-picker input { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; opacity: 0; cursor: pointer; }
.version-file-picker b { color: var(--brand-strong); font-weight: 500; }
.version-upload-actions { justify-content: flex-end; }
.version-upload-actions .button { font-size: 13px; }
.version-list { max-height: 320px; overflow: auto; scrollbar-width: thin; }
.version-card {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
  gap: 10px; padding: 12px 3px; border-top: 1px solid var(--border-soft);
}
.version-card-main { min-width: 0; }
.version-identity strong { font-size: 14px; }
.version-card time { display: block; margin-top: 4px; color: var(--muted); font-size: 12px; }
.version-badge { padding: 1px 7px; border-radius: 6px; background: #f1f4f1; color: var(--muted); font-size: 12px; }
.version-badge.is-current { background: var(--brand-soft); color: var(--brand-strong); }
.version-badge.is-pending { background: #fff0d4; color: #895407; }
.version-badge.is-failed { color: #a33c2f; background: var(--coral-soft); }
.version-lineage { font-size: 12px; margin: 6px 0 0; color: #80613a; }
.version-action {
  display: inline-flex; align-items: center; justify-content: center; gap: 4px; min-height: 30px; padding: 4px 8px;
  border: 1px solid var(--border); border-radius: 7px; background: var(--surface); cursor: pointer;
  color: var(--text); font: inherit; text-decoration: none; white-space: nowrap;
}
.version-action:hover:not(:disabled), .version-action[aria-expanded=true] { border-color: #a6cbb3; background: #f4faf6; }
.version-action.activate, .version-action.rollback { color: var(--brand-strong); }
.version-action:disabled { cursor: not-allowed; opacity: .5; }
.version-detail { flex: 1 1 100%; min-width: 0; padding: 10px; background: var(--surface-subtle); border-radius: 8px; color: var(--muted); }
.version-detail p { margin: 0; }
.version-requirements article { display: grid; grid-template-columns: 62px minmax(0, 1fr) auto; align-items: start; padding: 6px 0; gap: 8px; }
.version-requirements strong { color: var(--ink); font-weight: 500; }
.version-requirements small { font-size: 11px; }
@container (max-width: 382px) {
  .version-upload { padding: 12px; }
  .version-requirements article { grid-template-columns: minmax(0, 1fr); gap: 2px; }
}
</style>
