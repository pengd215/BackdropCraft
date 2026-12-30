import { test } from 'node:test'
import assert from 'node:assert/strict'
import { preferredModel, progressLabel } from '../src/model_setup.ts'

test('model defaults preserve the active choice and prefer local files', () => {
  const both = { destination: 'D', installed: { u2net: 'a', u2netp: 'b' } }
  assert.equal(preferredModel(both), 'u2net')
  assert.equal(preferredModel(both, 'u2netp'), 'u2netp')
  assert.equal(preferredModel({ destination: 'D', installed: { u2netp: 'b' } }), 'u2netp')
  assert.equal(preferredModel({ destination: 'D', installed: {} }), 'u2net')
  assert.equal(preferredModel({ destination: 'D', installed: { 'birefnet-lite': 'c' } }), 'birefnet-lite')
  assert.equal(preferredModel({ destination: 'D', installed: { u2net: 'a', 'birefnet-lite': 'c' } }), 'u2net')
})

test('only actual transfers report byte counts', () => {
  assert.match(progressLabel({ prompt: true, phase: 'downloading', received: 1048576, total: 2097152 }), /1.0 \/ 2.0 MB/)
  assert.match(progressLabel({ prompt: false, phase: 'cancelling' }), /取消/)
  assert.match(progressLabel({ prompt: false, phase: 'starting' }), /正在启动/)
  assert.equal(progressLabel({ prompt: false, phase: 'failed' }), '')
})

test('shows estimated download time only when the transfer rate is known', () => {
  const state = { prompt: true, phase: 'downloading' as const, received: 0, total: 10485760 }
  assert.match(progressLabel(state), /正在连接/)
  state.received = 1048576
  assert.match(progressLabel({ ...state, bytes_per_second: 1048576 }), /1.0 MB\/s · 下载还需约 9 秒/)
  assert.match(progressLabel({ ...state, bytes_per_second: 65536 }), /64 KB\/s · 下载还需约 3 分钟/)
  assert.doesNotMatch(progressLabel({ ...state, bytes_per_second: 0 }), /下载还需/)
  assert.doesNotMatch(progressLabel({ ...state, phase: 'starting', bytes_per_second: 10 }), /下载还需/)
})
