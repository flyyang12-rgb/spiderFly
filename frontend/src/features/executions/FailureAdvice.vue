<script setup>
import { computed } from 'vue'

const props = defineProps({ message: String, status: String })
const advice = computed(() => {
  const text = props.message || ''
  if (props.status === 'timeout') return ['运行超时', '查看最后一条日志，确认任务停在哪一步，再核对超时设置。']
  if (/ModuleNotFoundError|No module named/i.test(text)) return ['缺少 Python 模块', '核对模块名和任务依赖，确认运行这项任务的电脑已安装所需依赖。']
  if (/PermissionError|Access is denied|拒绝访问/i.test(text)) return ['访问被拒绝', '检查运行账号的访问权限。如果正在写文件，请确认文件没有被占用。']
  if (/FileNotFoundError|No such file or directory/i.test(text)) return ['找不到文件或目录', '核对日志中的路径，确认文件在执行任务的电脑上存在。']
  if (/ConnectionError|ReadTimeout|ConnectTimeout|ECONNREFUSED|连接超时/i.test(text)) return ['连接异常', '在执行任务的电脑上检查网络和目标服务是否可用。']
  return ['排查建议', '查看本次运行日志。重新运行前，请确认已写入的数据不会重复。']
})
</script>

<template>
  <section class="failure-advice" aria-label="异常排查">
    <strong>{{ advice[0] }}</strong>
    <div>{{ advice[1] }}</div>
    <slot />
  </section>
</template>

<style scoped>
.failure-advice { min-width: 0; padding: 14px 16px; border: 1px solid #f2d2cc; border-radius: 12px; background: #fff6f4; color: #743426; font-size: 14px; line-height: 1.6; overflow-wrap: anywhere; }
strong { display: block; color: #a53c25; margin-bottom: 4px; }
::slotted(p) { margin: 8px 0 0; max-height: 100px; overflow: auto; white-space: pre-wrap; }
</style>
