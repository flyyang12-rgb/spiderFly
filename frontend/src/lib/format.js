import { triggerOptions, weekdayOptions } from './constants.js'

// Shorten public schema names only in the UI. Searches and saves use the original values.
export function publicTableLabel(text) {
  return text.replace(/(^|[,，、;；\r\n])([ \t]*)(?:[^.,，、;；\s]+\.)?public\.(?=[^,，、;；\s])/gi, '$1$2')
}

export function tableLabel(value, separator = '、') {
  const text = Array.isArray(value) ? value.join(separator) : value || ''
  if (/[,，、;；\r\n]/.test(text)) return publicTableLabel(text)
  return text.trim().split('.').at(-1)?.trim() || text
}

export function triggerConfig(form) {
  if (form.trigger_type === 'interval') return { value: Number(form.interval_value), unit: form.interval_unit }
  if (form.trigger_type === 'daily') return { time: form.daily_time }
  if (form.trigger_type === 'weekly') return { weekdays: form.weekly_days, time: form.weekly_time }
  if (form.trigger_type === 'monthly') return { day: form.monthly_day === 'last' ? 'last' : Number(form.monthly_day), time: form.monthly_time }
  if (form.trigger_type === 'cron') return { expression: String(form.cron_expression || '').trim() }
  return {}
}

export function taskOwnerKey(task) {
  const ownerId = Number(task?.owner_id === undefined ? task?.created_by : task.owner_id)
  return Number.isInteger(ownerId) && ownerId > 0 ? `user:${ownerId}` : 'legacy'
}

export function taskOwnerName(task) {
  const name = task.owner_id === undefined ? task.created_by_name : task.owner_name
  return name?.trim() || '待分配'
}

export function taskListName(task) {
  return task?.name || ''
}

export function shortNextRun(task, now) {
  if (!task.enabled || task.trigger_type === 'manual') return ''
  if (!task.next_run_at) return nextRunText(task)
  const date = shanghaiDateKey(task.next_run_at)
  const today = shanghaiDateKey(now)
  const clock = formatClock(task.next_run_at)
  return (date.slice(0, 4) === today.slice(0, 4) ? date.slice(5) : date) + ' ' + clock
}

export function triggerLabel(type) {
  return triggerOptions.find((item) => item.value === type)?.label || type
}

export function triggerDetail(task) {
  const config = task.trigger_config || {}
  if (task.trigger_type === 'interval') return `结束后间隔 ${config.value} ${{ seconds: '秒', minutes: '分钟', hours: '小时', days: '天' }[config.unit] || config.unit}`
  if (task.trigger_type === 'cron') return '保留原计划 · 北京时间'
  if (task.trigger_type === 'daily') return '每天 ' + config.time
  if (task.trigger_type === 'monthly') return `${config.day === 'last' ? '每月最后一天' : Number(config.day) === 1 ? '每月一号' : `每月 ${config.day} 号`} ${config.time}`
  if (task.trigger_type === 'weekly') {
    const days = (config.weekdays || [])
      .map((day) => weekdayOptions.find((item) => item.value === day)?.label)
      .join('、')
    return '周' + days + ' ' + config.time
  }
  return '按需手动运行'
}

export function runCaption(run) {
  const computer = run.kind === 'remote' ? run.host_name || 'Agent' : '主控部署机'
  return computer + ' · #' + run.id
}

export function sourceLabel(source) {
  return { schedule: '定时调度', maintenance: '重跑调度' }[source] || '手动运行'
}

export function programStatusLabel(status) {
  return { preparing: '准备环境', uncertain: '状态待确认', stopping: '正在停止' }[status] || statusLabel(status)
}

export function statusLabel(status) {
  return (
    {
      idle: '尚未运行',
      pending: '排队中',
      running: '运行中',
      success: '成功',
      failed: '失败',
      timeout: '超时',
      cancelled: '已取消',
    }[status] ||
    status ||
    '未知'
  )
}

export function businessOutcomeLabel(outcome) {
  return (
    {
      success: '业务成功',
      failure: '业务失败',
      manual_required: '需要人工介入',
    }[outcome] ||
    outcome ||
    '—'
  )
}

export function envStatusLabel(status) {
  return (
    {
      ready: 'Python 就绪',
      building: '准备中',
      failed: '准备失败',
      pending: '准备中',
      not_built: '准备中',
    }[status] ||
    status ||
    '未知'
  )
}

export function roleLabel(role) {
  return { super_admin: '超级管理员', admin: '管理员', operator: '普通成员' }[role] || role
}

export function auditActionLabel(action) {
  const map = {
    remote_run_create: '分发任务',
    remote_run_finished: '远程运行结束',
    remote_run_stop: '停止远程运行',
    prune_history: '清理运行历史',
    prune_history_daily: '定时清理历史',
    restore_recent_history: '恢复运行历史',
    agent_enrollment_code: '生成接入码',
    agent_register: '申请接入',
    agent_approve: '批准接入',
    agent_reject: '拒绝接入',
    agent_revoke: '撤销接入',
    agent_mode: '更改调度模式',
    agent_delete: '永久删除电脑',
    ai_create_task: 'AI 创建任务',
    ai_settings: '更新模型配置',
    delete_ai_thread: '删除 AI 对话',
    ai_upload_program: '上传程序',
    maintenance_budget: '调整维护预算',
    version_activate: '启用版本',
    version_upload: '上传版本',
    update_project_package: '更新项目包',
    restore_project_package: '回退项目包',
    local_automation_rejudge: '重新判断结果',
    local_automation_reply: '回复原会话',
    local_automation_explain: '解读运行记录',
    resolve_issue: '标记异常已处理',
    undo_resolve_issue: '撤销异常已处理',
    rerun_local_yingdao: '发起本机影刀重跑',
    stop_local_yingdao: '停止本机影刀重跑',
    rerun_cloud_yingdao: '发起调度机影刀重跑',
    stop_cloud_yingdao: '停止调度机影刀重跑',
    login: '登录系统',
    login_failed: '登录失败',
    logout: '退出登录',
    change_password: '修改密码',
    update_user: '修改成员',
    delete_user: '删除成员',
    create_task: '创建任务',
    update_task: '修改任务',
    transfer_task: '转交任务',
    maintenance_rollback: '启用历史版本',
    delete_task: '删除任务',
    archive_task: '删除任务',
    run_task: '发起运行',
    cancel_execution: '取消执行',
    force_stop_execution: '强制停止',
    create_app: '创建任务',
    delete_app: '清理旧任务',
    remove_app: '清理旧任务',
    rebuild_app: '修复运行环境',
    rebuild_environment: '修复运行环境',
    create_user: '创建成员',
    create_ego_profile: '新增 Ego 账号',
    update_ego_profile: '修改 Ego 账号',
    delete_ego_profile: '删除 Ego 账号',
    agent_upgrade: '发起 Agent 升级',
    agent_upgrade_succeeded: 'Agent 升级成功',
    agent_upgrade_failed: 'Agent 升级失败',
  }
  return Object.hasOwn(map, action) ? map[action] : action || '系统操作'
}

export function formatDuration(value, unit = '秒') {
  if (value == null) return '—'
  const seconds = Math.max(0, Number(value) || 0) / 1000
  const display =
    seconds < 1
      ? seconds.toFixed(3)
      : seconds
          .toFixed(2)
          .replace(/\.00$/, '')
          .replace(/(\.\d)0$/, '$1')
  return display + unit
}

export function compactDuration(ms) {
  if (ms == null) return ''
  const sec = Math.max(0, Number(ms) || 0) / 1000
  if (sec < 1) return '<1秒'
  if (sec < 10) return Number(sec.toFixed(1)) + '秒'
  const total = Math.round(sec)
  if (total < 60) return total + '秒'
  const m = Math.floor(total / 60), s = total % 60
  return s ? `${m}分${s}秒` : `${m}分钟`
}

export function formatMaintenanceTimings(timings) {
  if (!Array.isArray(timings)) return ''
  return timings
    .filter(stage => typeof stage?.label === 'string' && stage.label.trim() &&
      Number.isFinite(stage.seconds) && stage.seconds >= 0)
    .map(({ label, seconds }) => label.trim() + ' ' + (seconds === 0 ? '0秒' : compactDuration(seconds * 1000)))
    .join(' · ')
}

// History shows the two largest units. The cell title keeps the exact time in seconds.
export function formatHistoryDuration(ms) {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return '—'
  if (ms < 60000) return ms / 1000 + ' 秒'
  const seconds = Math.round(ms / 1000)
  if (seconds < 3600) {
    const minutes = Math.floor(seconds / 60)
    return seconds % 60 ? minutes + '分' + seconds % 60 + '秒' : minutes + ' 分钟'
  }
  const minutes = Math.round(ms / 60000)
  const hours = Math.floor(minutes / 60)
  return minutes % 60 ? hours + '时' + minutes % 60 + '分' : hours + ' 小时'
}

export function formatFileSize(value) {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) return '大小未知'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let size = value
  let unit = 0
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024
    unit += 1
  }
  return size.toLocaleString('zh-CN', { maximumFractionDigits: unit ? 1 : 0 }) + ' ' + units[unit]
}

export function formatTime(value) {
  return value ? new Date(value).toLocaleString('zh-CN', { hour12: false, timeZone: 'Asia/Shanghai' }) : '—'
}

export function timestampOf(value) {
  const timestamp = value ? new Date(value).getTime() : 0
  return Number.isFinite(timestamp) ? timestamp : 0
}

const shanghaiCalendar = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
})

export function shanghaiDateKey(value) {
  const timestamp = timestampOf(value)
  if (!timestamp) return ''
  const parts = shanghaiCalendar.formatToParts(new Date(timestamp))
  const values = Object.fromEntries(parts.map((part) => [part.type, part.value]))
  return `${values.year}-${values.month}-${values.day}`
}

const clockWithSeconds = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', hourCycle: 'h23', hour: '2-digit', minute: '2-digit', second: '2-digit',
})

export function compactTime(value, { showToday = true, now = Date.now() } = {}) {
  const date = shanghaiDateKey(value)
  if (!date) return '—'
  const day = date === shanghaiDateKey(now) ? (showToday ? '今天' : '')
    : date === shanghaiDateKey(now - 86400000) ? '昨天' : date
  const clock = clockWithSeconds.format(new Date(value))
  return day ? day + ' ' + clock : clock
}

export function formatClock(value) {
  return value
    ? new Date(value).toLocaleTimeString('zh-CN', {
        hour12: false,
        hour: '2-digit',
        minute: '2-digit',
        timeZone: 'Asia/Shanghai',
      })
    : '—'
}

export function requesterName(item) {
  return item.requested_by_name || item.requested_by_username || '系统调度'
}

export function auditActor(item) {
  if (item.actor_name || item.user_display_name) return item.actor_name || item.user_display_name
  if (item.user_id == null && item.username === 'agent') return '执行端'
  if (item.user_id == null && item.username === 'system') return '系统'
  return item.username || '系统'
}

export function auditTarget(item) {
  if (item.target_name) return item.target_name
  const [type, id] = item.target_type ? [item.target_type, item.target_id]
    : item.resource_type ? [item.resource_type, item.resource_id] : [item.entity_type, item.entity_id]
  if (!type) return '—'
  const labels = {
    agent_host: '宿主机', execution: '运行记录', task: '任务', app: '程序', user: '成员',
    ego_profile: 'Ego 账号',
    ai: '模型配置', ai_thread: 'AI 对话', local_automation: '本机自动化',
  }
  const name = Object.hasOwn(labels, type) ? labels[type] : type
  return id == null ? name : name + ' #' + id
}

// Translate only the controller's fixed templates. Keep free text and unknown formats intact.
export function auditDetail(item) {
  const raw = item.summary || item.detail || item.description || item.message || '—'
  if (item.action === 'remote_run_finished') {
    const match = /^远程运行 (\d+)：(succeeded|failed|timed_out|cancelled)$/.exec(raw)
    if (match) {
      const status = { succeeded: 'success', timed_out: 'timeout' }[match[2]] || match[2]
      return { raw, text: '运行 #' + match[1], status, label: statusLabel(status) }
    }
  }
  if (item.action === 'remote_run_create') {
    const match = /^分发任务 (\d+)，远程运行 (\d+)$/.exec(raw)
    if (match) return { raw, text: '任务 #' + match[1] + ' → 运行 #' + match[2] }
  }
  return { raw, text: raw }
}

export function nextRunText(object) {
  if (!object.enabled || object.trigger_type === 'manual') return '—'
  if (object.next_run_at) return formatTime(object.next_run_at)
  if (object.first_environment_ready === 0 && !object.target_host_id) return '依赖准备中'
  return object.trigger_type === 'interval' ? '本次结束后计算' : '待计算'
}
