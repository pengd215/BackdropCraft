import test from 'node:test'
import assert from 'node:assert/strict'
import { recommended, releaseNotes, type Release, type UpdateState } from '../src/updates.ts'

function release(tag: string, channel: Release['channel']): Release {
  return { tag, channel, date: '', notes: '', installer: { name: 'setup.exe', size: 111 } }
}
const preview = release('v2.0.0.dev1', 'preview')
const current = release('v1.5.0', 'stable')
const older = release('v1.3.0', 'stable')
const state: UpdateState = {
  releases: [preview, current, older], current: '1.2.0', latest: current.tag,
  preferences: { automatic: false, skipped: null }, offline: false,
  source: 'api', checked_at: null, recent: preview.tag,
}

test('recommend a stable version with Windows assets over previews or metadata alone', () => {
  assert.equal(recommended(state), current)
  assert.equal(recommended({ ...state, releases: [preview, { ...current, installer: null }, older] }), older)
  assert.equal(recommended({ ...state, releases: [preview, release('v2.0.1', 'unknown')] }), undefined)
})

test('skipping the current suggestion does not trigger another prompt for older versions', () => {
  const skipped = { ...state, preferences: { automatic: true, skipped: current.tag } }
  assert.equal(recommended(skipped), undefined)
  const newer = release('v1.6.0', 'stable')
  assert.equal(recommended({ ...skipped, releases: [newer, ...state.releases] }), newer)
})

test('bilingual notes preserve headings within each language, with a readable fallback', () => {
  const notes = '## 中文\r\n### 修复\r\n- 水印\r\n## English\r\n### Fixes\r\n- Watermark'
  assert.equal(releaseNotes(notes, 'zh-CN'), '### 修复\r\n- 水印')
  assert.equal(releaseNotes(notes, 'en'), '### Fixes\r\n- Watermark')
  assert.equal(releaseNotes('## English\nOnly English', 'zh-CN'), 'Only English')
  assert.equal(releaseNotes('Plain notes <img>', 'en'), 'Plain notes <img>')
})
