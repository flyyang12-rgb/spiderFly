import { test } from 'node:test'
import assert from 'node:assert/strict'
import { auditActionLabel, auditActor, auditDetail, auditTarget } from '../src/lib/format.js'

test('操作记录区分系统身份和同名账号，保留对象编号和未知操作', () => {
  assert.equal(auditActor({ username: 'agent' }), '执行端')
  assert.equal(auditActor({ username: 'system', user_id: null }), '系统')
  assert.equal(auditActor({ username: 'agent', user_id: 1 }), 'agent')
  assert.equal(auditTarget({ target_type: 'agent_host', target_id: 4 }), '宿主机 #4')
  assert.equal(auditTarget({ target_type: 'execution' }), '运行记录')
  assert.equal(auditActionLabel('prune_history_daily'), '定时清理历史')
  assert.equal(auditActionLabel('restore_recent_history'), '恢复运行历史')
  assert.equal(auditActionLabel('unknown_event'), 'unknown_event')
})

test('操作记录只转换已知的远程运行模板，保留其他说明和原文', () => {
  for (const [code, label] of Object.entries({ succeeded: '成功', failed: '失败', timed_out: '超时', cancelled: '已取消' })) {
    const summary = '远程运行 741：' + code
    const detail = auditDetail({ action: 'remote_run_finished', summary })
    assert.equal(detail.label, label)
    assert.equal(detail.raw, summary)
    assert.equal(detail.text, '运行 #741')
  }
  const summary = '分发任务 6，远程运行 741'
  assert.equal(auditDetail({ action: 'remote_run_create', summary }).text, '任务 #6 → 运行 #741')
  assert.equal(auditDetail({ action: 'update_task', summary }).text, summary)
  const custom = '远程运行 741：failed，保留原文'
  assert.equal(auditDetail({ action: 'remote_run_finished', summary: custom }).text, custom)
})
