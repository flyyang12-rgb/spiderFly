// 说明保留入库表原行，统计栏复用其中的表名。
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
