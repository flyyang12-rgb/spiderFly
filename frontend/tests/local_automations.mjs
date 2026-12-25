import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createServer } from 'vite'
import { fileURLToPath } from 'node:url'

const server = await createServer({ root: fileURLToPath(new URL('../', import.meta.url)), configFile: false, logLevel: 'error', server: { middlewareMode: true, hmr: false } })
try {
  const { buildT3DebugPrompt, buildT3OpenPrompt } = await server.ssrLoadModule('/src/lib/localT3.js')
  const instruction = '按 AGENTS.md 修复异常，验证前不发业务通知，通过后发布并补发通知。'
  await test('打开项目只复制两行', () => {
    assert.equal(buildT3OpenPrompt('D:/demo'), '先读 AGENTS.md\n目录：D:/demo')
  })
  await test('排错指令优先复制三行初步分析，仅缺少分析时使用日志', () => {
    const details = { name: '下载', source: '云触发器', time: '2026-12-25T05:17:00Z', machine: 'QA',
      tables: ['Nas', '单据'], analysis: '等待超时', reason: '旧原因', excerpt: '记录 错误: 等待\n超时' }
    const header = instruction + '\n目录：D:/demo'
    assert.equal(buildT3DebugPrompt('D:/demo', details),
      header + '\n异常：等待超时')
    assert.equal(buildT3DebugPrompt('D:/demo', { name: '下载', source: ' ', tables: [''] }), header + '\n异常：原因待确认，请查看日志')
    assert.equal(buildT3DebugPrompt('D:/demo', { name: '下载', status: '失败', reason: '等待超时', excerpt: '等待' }),
      header + '\n异常：等待超时')
    for (const analysis of ['', '原因待确认，请查看日志']) {
      assert.equal(buildT3DebugPrompt('D:/demo', { name: '下载', analysis, excerpt: details.excerpt }),
        header + '\n日志：\n' + details.excerpt)
    }
  })
  const { watchDebugDetails } = await server.ssrLoadModule('/src/features/localAutomations/watches.js')
  await test('影刀只对最新失败使用抽屉提示，成功记录保留日志', () => {
    const latest = { state: 'failed', reason: '原始原因' }
    const watch = { latest }
    const analysis = run => watchDebugDetails(watch, run, [], '抽屉提示').analysis
    assert.equal(analysis(latest), '抽屉提示')
    assert.equal(analysis({ ...latest }), '原始原因')
    latest.failure_reason = '已分析'
    assert.equal(analysis(latest), '已分析')
    assert.equal(analysis({ ...latest, state: 'success' }), '')
  })
  await test('排错指令保留目录、代理对和超长日志末尾', () => {
    const path = 'D:/Workspace/市场部/项目(一)'
    const prompt = buildT3DebugPrompt(path, '异常原因' + '🔍'.repeat(12000) + '日志末尾')
    assert.ok(prompt.startsWith(instruction + '\n目录：' + path + '\n'))
    assert.ok(prompt.includes('异常原因') && prompt.endsWith('日志末尾'))
    assert.ok(prompt.length <= 12000 && !/[\uD800-\uDFFF]/u.test(prompt))
  })
  const { splitTables, projectUrl, watchRow, watchRows, period, contextText, plainText, planLabel } = await server.ssrLoadModule('/src/features/localAutomations/watches.js')
  await test('project paths are encoded without injecting a prompt and table names deduplicate', () => {
    const path = 'D:/项目/订单 & 退款'
    const url = new URL(projectUrl(path))
    assert.equal(url.searchParams.get('path'), path)
    for (const invalid of ['D:/', '../other', 'D:/work/../project', '//network/path', 'https://example.org', 'D:/x?prompt=abc', 'D:/x\x7f', 'D:/x./y', 'D:/x '])
      assert.equal(projectUrl(invalid), '')
    assert.equal(url.searchParams.size, 1)
    assert.deepEqual(splitTables('订单，退款、订单'), ['订单','退款'])
    assert.equal(period('工作日'), '每周')
    assert.equal(period('单次'), '不定时')
  })
  await test('distinct times retain their own status, machine and unassigned cloud errors stay visible', () => {
    const w = { origin:'cloud', id:1, latest:{state:'failed', machine:'kaoya@zjkq'}, failures:1, plans:[{frequency:'每日'}, {frequency:'每周'}] }
    assert.equal(watchRows(w,true)[0].failures,1)
    assert.equal(watchRows(w,true)[0].machine,'kaoya@zjkq')
    w.plans[0].clock = '11:00'
    w.plans[1] = {frequency:'每周',clock:'16:30',latest:w.latest,failures:1}
    const [am,pm] = watchRows(w,true)
    assert.deepEqual(am.periods,['每日'])
    assert.equal(am.clock,'11:00')
    assert.equal(am.state.label,'未匹配')
    assert.equal(am.machine,'kaoya@zjkq')
    assert.equal(pm.state.label,'失败')
    assert.equal(pm.machine,'kaoya@zjkq')
    assert.notEqual(am.key,pm.key)
    assert.equal(watchRow({ origin:'cloud', id:2, latest:null, lastMachine:'bot@node2', plans:[{frequency:'每日',clock:'08:00'}], tables:[] }, true).machine, 'bot@node2')
    assert.equal(watchRow({ origin:'personal', id:'p1', latest:null, plans:[{frequency:'每日',clock:'08:00'}], tables:[] }, true).machine, '本机')
  })
  await test('mixed cadences keep today’s failure count after recovery', () => {
    const row = watchRow({ id:1, latest:{state:'success'}, failures:2, plans:[{frequency:'每日'},{frequency:'每周'}] }, true)
    assert.equal(row.state.label, '成功')
    assert.deepEqual(row.periods, ['每日','每周'])
    assert.equal(row.failures, 2)
    assert.match(contextText({ name:'测试', app_uuid:'uuid', tables:[] }, {job_uuid:'run'},[{text:'异常原因'}]), /异常原因/)
  })
  await test('red lines in a successful run describe a log error without claiming failure', () => {
    const watch = { name:'报表', tables:[] }
    const logs = [{ level:'错误', text:'下载超时' }, { level:'info', text:'结束' }]
    const text = contextText(watch, { state:'success' }, logs)
    assert.match(text, /^请结合项目 AGENTS.md 和源码，排查这次影刀运行日志中的错误原因。/)
    assert.match(text, /错误 下载超时/)
    assert.doesNotMatch(text, /结束/)
    assert.match(contextText(watch, { state:'failed' }, logs), /排查这次影刀运行失败的原因。/)
  })
  await test('display names and error summaries omit technical identifiers', () => {
    const id = 'e5069754-7413-4323-a589-9901d0101161'
    assert.equal(plainText('请求失败 (UUID: ' + id + ')'), '请求失败')
    assert.equal(planLabel({frequency:'每月', rule:'0 0 8 1 * ?', name:'汇总'}), '每月 1 日 08:00 · 汇总')
    assert.equal(planLabel({frequency:'每日', rule:'*/15 * * * *',name:'轮询'}),'每日 · 轮询')
    const text = contextText({name:'汇总', app_uuid:id, tables:[]},{job_uuid:id},[{text:'下载失败，运行 UUID：'+id}])
    assert.match(text,/下载失败/)
    assert.ok(!text.includes(id) && !text.includes('UUID'))
  })
} finally { await server.close() }
