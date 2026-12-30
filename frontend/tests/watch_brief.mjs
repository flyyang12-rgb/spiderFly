import assert from 'node:assert/strict'
import { test } from 'node:test'
import { watchBrief, briefText } from '../src/features/localAutomations/watchBrief.js'

const read = (...args) => briefText(watchBrief(...args))

test('已缓存的长分析也只显示一句，原始报错保留', () => {
  const login = '未确认demo自营店京准通登录态及原生请求客户端，请先执行Chrome登录'
  assert.equal(read(login + '（没能确认店铺登录状态）', null, login), '京准通登录状态未确认')
  assert.equal(read('商智登录已提交，等待目标自营店超时（目标店铺等待超时）'), '商智已提交登录，确认自营店超时')
  assert.equal(read('等待手机验证码超时（程序没等到验证码）'), '没等到手机验证码')
  assert.equal(read('HTTP 429（请求太频繁，对方暂时不再接收）'), 'HTTP 429（请求太频繁）')
  const detail = { message: '等待商品效果报表超时，已检查 6 次', note: '下载管理里没找到可用的新报表，这不代表当天没数据' }
  assert.equal(read('旧报表提示', detail), '商品效果报表超时（没找到可下载的新报表）')
  assert.equal(detail.message, '等待商品效果报表超时，已检查 6 次')
})

test('明确的验证要求、独立错误和日志自带的括号保留', () => {
  const fact = '商智登录已提交，等待目标自营店超时'
  for (const text of [fact + '，请本人扫码', fact + '，接口返回 HTTP 503', '验证码输入框没找到', '需本人输入短信验证码']) {
    assert.equal(read(text), text)
  }
  const original = '下载超时（请查看导出任务）'
  assert.equal(read(original, undefined, original), original)
  assert.equal(read('报表下载超时（可能是网络慢）'), '报表下载超时')
  assert.equal(read('解析失败（没找到日期列）'), '解析失败（没找到日期列）')
})

test('多项错误各自保留对象和结果', () => {
  const steps = [{label: '关键词详情', message: '部分数据未入库'}, {label: '店铺词下商品', message: '请检查登录和权限'}]
  assert.equal(read('汇总', {steps}), '关键词详情有数据未入库，店铺词下商品需核对登录和权限')
})
