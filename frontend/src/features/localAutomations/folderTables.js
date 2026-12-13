// Older Agents and LAN clients can opt into a local scan. No project files are uploaded.
export async function folderTables(files, project) {
  const root = files[0]?.webkitRelativePath.split('/')[0]
  const expected = project.replace(/[\\/]+$/, '').split(/[\\/]/).pop()
  if (!root || expected.toLowerCase() !== root.toLowerCase()) throw Error('请选择绑定的项目文件夹')
  const doc = files.find(f => f.webkitRelativePath.toLowerCase() === (root + '/agents.md').toLowerCase())
  const tables = new Set()
  let section = false, unknown = false, none = false
  if (doc && doc.size < 262144) {
    for (const raw of (await doc.text()).split(/\r?\n/)) {
      let text = raw.trim().replace(/[\x60*]/g, '').replace(/^[#|+\s-]+|[|\s]+$/g, '')
      const title = /^(?:涉及(?:的数据|数据)?表|关联(?:数据)?表|入库表|数据表)(?:[:：|\s]+(.*))?$/.exec(text)
      if (title) { section = true; text = (title[1] || '').replace(/。$/, '') }
      else if (/^\s*#/.test(raw) || /^[^:：|]+[:：]/.test(text)) { section = false; continue }
      else if (!section || !/^\s*[-*|+\x60]/.test(raw)) continue
      if (!text || text.startsWith('表名') || /^[-: |]+$/.test(text)) continue
      if (/^(?:不涉及|无|无需入库|不适用|不入库|无入库操作)$/.test(text)) { none = true; continue }
      for (const name of text.split('|')[0].replace(/[（(][^()（）]*[)）]/g, '').split(/[\s,，;；、]+/).filter(Boolean)) {
        if (/待确认|待核实|未知|暂无|未确认|待补/.test(name) || !/^[\p{L}\p{N}_$.-]+$/u.test(name)) unknown = true
        else tables.add(name)
      }
    }
    if (!unknown && (tables.size || none)) return { tables: [...tables], source: 'AGENTS.md' }
  }
  let budget = 8388608
  const hasCode = files.some(f => f.webkitRelativePath.startsWith(root + '/code/'))
  for (const f of files) {
    if (hasCode && !f.webkitRelativePath.startsWith(root + '/code/')) continue
    if (/\/(?:work|docs|sop|tests?|logs|data|node_modules|venv|\.[^/]+)\//i.test(f.webkitRelativePath)
        || !/\.(py|flow|sql|xaml|json)$/i.test(f.name) || f.size > 2097152) continue
    if ((budget -= f.size) < 0) break
    const text = (await f.text()).replace(/[\x60]/g, '').replace(/^\s*(?:#|--).*$/gm, '')
    const matches = text.matchAll(/(?:\b(?:insert\s+(?:ignore\s+)?into|replace\s+into|merge\s+into|delete\s+from|update|copy)\s+["\[]?|\.to_sql\(\s*(?:name\s*=\s*)?['"]|["']?(?:table_name|tableName|target_table)["']?\s*[:=]\s*["'])([\p{L}\p{N}_$.-]+)(?=["'\]\s(;]|$)/giu)
    for (const match of matches) if (match[1].toLowerCase() !== 'set') tables.add(match[1])
  }
  return { tables: [...tables], source: '项目源码', partial: true }
}
