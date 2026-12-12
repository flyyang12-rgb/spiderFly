// 说明保留入库表原行，统计栏复用其中的表名。
export function taskDescription(description = '') {
  const body = []
  const tables = new Set()
  for (const line of (description || '').split(/\r?\n/)) {
    const text = line.trim()
    // 兼容仍带有旧版知识库链接的说明。
    if (/^知识库(?:(?:\s*[:：]\s*|\s+)https?:\/\/\S+)?$/i.test(text)) continue
    body.push(line)
    const match = /^(?:入库表|关联数据表)(?:\s*[:：]\s*|\s+)(.*)$/.exec(text)
    if (!match) continue
    for (const name of match[1].split(/[,，、;；]/)) {
      if (name.trim()) tables.add(name.trim())
    }
  }
  return { body: body.join('\n').trim(), tables: [...tables] }
}
