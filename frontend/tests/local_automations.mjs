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
  await test('普通任务排错指令优先复制三行初步分析，仅缺少分析时使用日志', () => {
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
  const { watchDebugDetails, maintenanceBadge, maintenanceNote, watchRow } =
    await server.ssrLoadModule('/src/features/localAutomations/watches.js')
  const { automationEntry } = await server.ssrLoadModule('/src/lib/today.js')
  await test('影刀看板忽略旧主控的维护标记，按原运行和人工处理结果展示', () => {
    const latest = { state: 'failed', started: '2026-12-30T08:33:52+08:00', job_uuid: 'job', reason: '等待店铺超时' }
    const entry = () => automationEntry(watchRow({ origin: 'cloud', id: 1, plans: [], latest }, true), '2026-12-30')
    for (const label of ['等待排错', '失败', '维护成功']) {
      latest.maintenance = { label, busy: true }
      latest.maintenance_succeeded = true
      assert.equal(entry().issue, true)
      assert.equal(entry().label, '失败')
    }
  })
  await test('等待初步分析不显示维护状态，转人工显示橙色提示且操作提示只出现一次', () => {
    const waiting = { label: '', note: '', busy: true }
    const login = { label: '需人工处理', note: '请重新登录', busy: false }
    assert.equal(maintenanceBadge(waiting.label), null)
    assert.deepEqual(maintenanceBadge(login.label), { text: '需人工处理', tone: 'manual' })
    assert.equal(maintenanceNote('尚未获取报表', waiting), '')
    assert.equal(maintenanceNote('登录已过期', login), '请重新登录')
    assert.equal(maintenanceNote('登录已过期，请重新登录', login), '')
    const legacy = { label: '需人工处理', note: '请核对业务回执、人工验证或重试状态' }
    assert.equal(maintenanceNote('2027-01-01 待人工处理，需要验证码（需要本人输入验证码）', legacy), '需要验证码，未启动自动维护')
    assert.equal(maintenanceNote('等待短信验证码超时', legacy), '需要短信验证码，未启动自动维护')
  })
  await test('Python 任务按维护阶段显示状态标签，不用操作锁推算结果', () => {
    for (const label of ['等待排错', 'T3 排错中', '待核验']) {
      assert.deepEqual(maintenanceBadge(label), { text: '维护中', tone: 'running' })
      assert.equal(maintenanceNote('缺少记录', { label, note: '原对话已结束，待核对修改、业务、版本及群回执' }), '')
    }
    assert.deepEqual(maintenanceBadge('维护成功'), { text: '维护成功', tone: 'success' })
    assert.deepEqual(maintenanceBadge('需人工处理'), { text: '需人工处理', tone: 'manual' })
    assert.deepEqual(maintenanceBadge('失败'), { text: '维护失败', tone: 'failed' })
    assert.equal(maintenanceNote('缺少记录', { label: '失败', note: '超时', busy: true }), '超时')
    for (const label of [undefined, '已停止', '需核对原对话', '待核对维护状态', '账号封禁，任务已停用']) {
      assert.equal(maintenanceBadge(label), null)
    }
  })
  await test('影刀维护说明与原业务分析分开，后续维护不沿用旧说明', () => {
    const reason = '等待示例店超时（没核对到店名）'
    const note = '远程排查中断，未完成验证。'
    assert.equal(maintenanceNote(reason, {label: '失败', note}), note)
    assert.equal(maintenanceNote('缺少记录', {label: '需核对原对话', note: '请核对原对话'}), '请核对原对话')
    assert.equal(maintenanceNote(reason, {label: '维护成功', note}), '')
    assert.equal(maintenanceNote(reason, null), '')
  })
  await test('维护区保留人工操作提示，原分析已包含的不重复', () => {
    const login = { label: '需人工处理', note: '账号、登录验证、审批或限流问题，请人工处理' }
    assert.equal(maintenanceNote('登录失效，请重新登录', login), '')
    assert.equal(maintenanceNote('登录失效', login), '请人工处理')
    const verify = { label: '需人工处理', note: '请完成验证' }
    assert.equal(maintenanceNote('请本人扫码完成登录', verify), '')
    assert.equal(maintenanceNote('等待店铺超时', verify), '请完成验证')
    const sms = '等待手机验证码超过120秒（程序没等到验证码）'
    const checked = { label: '失败', note: '程序没等到验证码。本次只排查了日志和代码，未重跑' }
    assert.equal(maintenanceNote(sms, checked), '本次只排查了日志和代码，未重跑')
    const review = { label: '需核对原对话', note: '原对话等待回答或审批', busy: true }
    assert.equal(maintenanceNote('原因待确认，请查看日志', review), review.note)
    assert.equal(maintenanceNote('缺少记录。', review), review.note)
    assert.equal(maintenanceNote('缺少记录', { label: '待核验', note: '回执不符，请核对' }), '回执不符，请核对')
  })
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
  const { splitTables, projectUrl, watchRows, period, plainText, planLabel } = await server.ssrLoadModule('/src/features/localAutomations/watches.js')
  await test('影刀列表按计划展示启停，未获取的状态留空', () => {
    const watch = { id: 1, origin: 'cloud', plans: [{frequency:'每日',clock:'07:30'}] }
    assert.equal(watchRow(watch, true).planEnabled, true)
    assert.equal(watchRow(watch, false).planEnabled, null)
    assert.equal(watchRow({ ...watch, plans: [] }, true).planEnabled, null)
    assert.equal(watchRow({ ...watch, plan_error: '读取失败' }, true).planEnabled, null)
    const personal = { ...watch, origin:'personal', plans:[{enabled:true}, {enabled:false}] }
    assert.deepEqual(watchRows(personal, false).map(r => r.planEnabled), [true, false])
  })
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
    const w = { origin:'cloud', id:1, latest:{state:'failed', machine:'旧执行机'}, failures:1, plans:[{frequency:'每日', machine:'甲机'}, {frequency:'每周', machine:'乙机'}] }
    assert.equal(watchRows(w,true)[0].failures,1)
    assert.equal(watchRows(w,true)[0].machine,'甲机、乙机')
    w.plans[0].clock = '11:00'
    w.plans[1] = {frequency:'每周',clock:'16:30',machine:'乙机',latest:w.latest,failures:1}
    const [am,pm] = watchRows(w,true)
    assert.deepEqual(am.periods,['每日'])
    assert.equal(am.clock,'11:00')
    assert.equal(am.state.label,'未匹配')
    assert.equal(am.machine,'甲机')
    assert.equal(pm.state.label,'失败')
    assert.equal(pm.machine,'乙机')
    assert.notEqual(am.key,pm.key)
    assert.equal(watchRow({ ...w, plans:[] }, true).machine, '')
    assert.equal(watchRow({ ...w, plans:[{frequency:'每日',clock:'08:00'}] }, true).machine, '')
    assert.equal(watchRow({ ...w, latest:null, plans:[{frequency:'每日',clock:'08:00',machine:'新机'}] }, true).machine, '新机')
    assert.equal(watchRow({ origin:'personal', id:'p1', latest:null, plans:[{frequency:'每日',clock:'08:00'}], tables:[] }, true).machine, '本机')
  })
  await test('mixed cadences keep today’s failure count after recovery', () => {
    const row = watchRow({ id:1, latest:{state:'success'}, failures:2, plans:[{frequency:'每日'},{frequency:'每周'}] }, true)
    assert.equal(row.state.label, '成功')
    assert.deepEqual(row.periods, ['每日','每周'])
    assert.equal(row.failures, 2)
  })
  await test('red lines in a successful run describe a log error without claiming failure', () => {
    const watch = { name:'报表', tables:[] }
    const logs = [{ level:'错误', text:'下载超时' }, { level:'info', text:'结束' }]
    const text = buildT3DebugPrompt('', watchDebugDetails(watch, { state:'success' }, logs))
    assert.equal(text, instruction + '\n任务：报表\n日志：\n错误 下载超时')
    assert.equal(buildT3DebugPrompt('', watchDebugDetails(watch, { state:'failed', reason:'超时' }, logs)),
      instruction + '\n任务：报表\n异常：超时\n日志：\n错误 下载超时')
  })
  await test('影刀排错保留信息行中的逐单原因，去除重复汇总、凭据和无关日志', () => {
    const reason = '已跳过 4 单｜待处理 2 单'
    const logs = ['开始执行', '待处理 A 请核对库房', '待处理 B 请核对库房', '待处理 B 请核对库房',
      '错误 token=private', '短信验证码 123456', '请核对 13800000001', reason]
      .map((text, i) => ({ text, level: i === 7 ? '错误' : '信息', time: '12:05:0' + i }))
    const details = watchDebugDetails({name:'示例03'}, {state:'failed',failure_reason:reason}, logs)
    assert.equal(buildT3DebugPrompt('D:/demo', details), instruction + '\n目录：D:/demo\n应用：示例03\n异常：' +
      reason + '\n日志：\n12:05:01 信息 待处理 A 请核对库房\n12:05:03 信息 待处理 B 请核对库房')
    const noisy = Array.from({length:12}, (_,i) => ({level:'信息', time:'10:30:00', text:'待处理 ' + i + '测'.repeat(500)}))
    const {excerpt} = watchDebugDetails({}, {}, [{level:'错误',text:'重点错误'}, ...noisy])
    assert.equal(excerpt.split('\n').length, 6)
    assert.ok(Array.from(excerpt).length <= 1500 && excerpt.includes('重点错误') && excerpt.includes('待处理 11'))
  })
  await test('display names and error summaries omit technical identifiers', () => {
    const id = 'e5069754-7413-4323-a589-9901d0101161'
    assert.equal(plainText('请求失败 (UUID: ' + id + ')'), '请求失败')
    assert.equal(planLabel({frequency:'每月', rule:'0 0 8 1 * ?', name:'汇总'}), '每月 1 日 08:00 · 汇总')
    assert.equal(planLabel({frequency:'每日', rule:'*/15 * * * *',name:'轮询'}),'每日 · 轮询')
    const text = buildT3DebugPrompt('', watchDebugDetails({name:'汇总', app_uuid:id, tables:[]},{job_uuid:id},[{text:'下载失败，运行 UUID：'+id}]))
    assert.match(text,/下载失败/)
    assert.ok(!text.includes(id) && !text.includes('UUID'))
  })
} finally { await server.close() }
