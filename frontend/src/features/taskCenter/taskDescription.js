import { triggerDetail } from '../../lib/format.js'

// 说明保留入库表原行，列表、搜索和详情复用其中的表名。
export function taskDescription(description = '') {
  const body = []
  const tables = new Set()
  for (const line of (description || '').split(/\r?\n/)) {
    const text = line.trim()
    // 兼容仍带有旧版知识库链接的说明。
    if (/^知识库(?:(?:\s*[:：]\s*|\s+)https?:\/\/\S+)?$/i.test(text)) continue
    body.push(line)
    const match = /^(?:入库表|关联数据表?)(?:\s*[:：]\s*|\s+)(.*)$/.exec(text)
    if (!match) continue
    for (const name of match[1].split(/[,，、;；]/)) {
      if (name.trim()) tables.add(name.trim())
    }
  }
  return { body: body.join('\n').trim(), tables: [...tables] }
}

// Existing tasks use both hand-written three-line notes and server-generated
// purpose + 入库表 rows. Keep the latter format so the server can retime it.
export function descriptionFields(value) {
  const lines = []
  const tables = []
  let project = '', marker = false
  for (const line of (value || '').split(/\r?\n/)) {
    const text = line.trim()
    const path = /^项目目录(?:\s*[:：]\s*|\s+)(.+)$/.exec(text)
    const table = /^(入库表|关联数据表?)(?:(?:\s*[:：]\s*|\s+)(.*))?$/.exec(text)
    if (path && !project) project = path[1]
    else if (table) {
      marker ||= table[1] === '入库表'
      if (table[2]) tables.push(table[2])
    } else if (/^定时计划(?:\s*[:：]\s*|\s+)/.test(text) && (project || tables.length)) {
      lines.push(text.replace(/^定时计划(?:\s*[:：]\s*|\s+)/, ''))
    } else lines.push(line)
  }
  return { project, tables: tables.join('、'), purpose: lines.join('\n'), marker }
}

// 详情和列表只去掉与实际计划相符的前缀。编辑仍需原文，供服务端修改时间。
function schedulePrefix(task, text, marker) {
  const config = task.trigger_config || {}
  if (task.trigger_type === 'manual') return marker && text.startsWith('手动') ? '手动' : ''
  if (task.trigger_type === 'cron') {
    const prefix = '按计划 ' + config.expression + ' '
    return config.expression && text.startsWith(prefix) ? prefix : ''
  }
  const schedule = triggerDetail(task).replace(/\s/g, '')
  if (task.trigger_type === 'interval') {
    const interval = /^(?:每|结束后间隔)\s*\d+\s*(?:秒|分钟|小时|天)/.exec(text)?.[0]
    return interval?.replace(/\s/g, '').replace(/^每/, '结束后间隔') === schedule ? interval : ''
  }
  const match = /^(?:北京时间\s*)?(每[天日]|每?周[一二三四五六日、]+|每月(?:最后一天|\s*(?:一|\d+)\s*[日号]))\s*(\d{1,2})(?:[:：](\d\d)|\s*点(?:\s*(\d{1,2})\s*分)?)/.exec(text)
  if (!match) return ''
  const [, frequency, hour, clockMinutes, minutes] = match
  const period = frequency.replace(/\s/g, '').replace(/^每日/, '每天').replace(/^每周/, '周')
    .replace(/^每月(一|\d+)日$/, '每月$1号').replace('每月1号', '每月一号')
  const clock = [hour, clockMinutes || minutes || '0'].map(n => n.padStart(2, '0')).join(':')
  return period + clock === schedule ? match[0] : ''
}

export function taskDetailFields(task) {
  const { body, tables } = taskDescription(task.description)
  const { project, purpose, marker } = descriptionFields(body)
  const text = purpose.trim()
  const prefix = schedulePrefix(task, text, marker)
  const rest = text.slice(prefix.length).trimStart()
  // “每天 7 点前”“每天 7 点半”等是业务条件，保留原句。
  if (!prefix || /^(?:[前后半至到整\d:：~～-]|以[前后]|之[前后])/.test(rest)) {
    return { project, tables, purpose: text }
  }
  return { project, tables, purpose: rest.replace(/^[，,、]\s*/, '') }
}

export function formatDescription({ project, tables, purpose, marker }) {
  const lines = [purpose.trim()]
  const targets = tables.split(/[,，、;；\n]/).map(name => name.trim()).filter(Boolean)
  if (targets.length) lines.push(...targets.map(name => '入库表　' + name))
  else if (marker) lines.push('入库表')
  if (project.trim()) lines.push('项目目录　' + project.trim())
  return lines.filter(Boolean).join('\n')
}

// Browser multipart uploads expand newlines to CRLF. JSON edits preserve LF.
export function descriptionLength(text, creating = false) {
  return (creating ? (text || '').replace(/\r?\n/g, '\r\n') : text || '').length
}
