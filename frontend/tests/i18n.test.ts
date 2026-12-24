import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { errorText, language, preferences, reasonText, t, tr } from '../src/i18n.ts'
import { elapsed, label, outputPath } from '../src/format.ts'
import { messages } from '../src/messages.ts'
import { prepareJobConfirmation } from '../src/jobActions.ts'
import type { Job } from '../src/types.ts'

test('settings switch changes current and historical labels, never output paths', () => {
  const original = preferences.value
  const path = outputPath('E:\\商品', '工作台/产品成图/001-01.png')
  try {
    assert.equal(language.value, 'zh-CN')
    assert.equal(t('设置', 'Settings'), '设置')
    assert.equal(label('running'), '处理中')
    assert.equal(elapsed(65000), '1分5秒')
    const job = { job_id: 'batch', revision: 8, can_retry: true, retryable_failed_count: 3 } as Job
    const confirmation = prepareJobConfirmation(job, { features: { retry: true, cancel: true, incremental_skip: false } }, 'failed')!
    assert.match(confirmation.scope, /共 3 张/)
    preferences.value = { language: 'en', single_priority: false }
    job.retryable_failed_count = 5
    assert.equal(language.value, 'en')
    assert.equal(label('running'), 'Processing')
    assert.equal(tr('工作台'), 'Workspace')
    assert.equal(elapsed(65000), '1m 5s')
    assert.match(confirmation.scope, /all 3 failed images/)
    assert.equal(outputPath('E:\\商品', '工作台/产品成图/001-01.png'), path)
    assert.equal(tr('constructor'), 'constructor')
    assert.equal(reasonText('positive_integer_required'), 'Enter a positive integer.')
    assert.match(reasonText('OPAQUE_OVERLAY'), /opaque/)
  } finally { preferences.value = original }
})

test('error messages follow the current language, including product conflicts', () => {
  const original = preferences.value
  try {
    for (const code of ['PRODUCT_PROTECTED', 'PRODUCT_EXISTS', 'PRODUCT_DIRECTORY_UNAVAILABLE', 'PRODUCT_MAPPING_CHANGED', 'INVALID_IMAGE', 'DISK_FULL', 'MODEL_LOAD_FAILED', 'OUTPUT_CONFLICT', 'WORKER_NOT_READY', 'MODEL_SETUP_FAILED']) {
      const stored = { code, message: '后端返回的中文提示' }
      preferences.value = { ...original, language: 'en' }
      assert.doesNotMatch(errorText(stored), /[\u3400-\u9fff]|operation could not finish/)
      preferences.value = original
      assert.match(errorText(stored), /[\u3400-\u9fff]/)
    }
  } finally { preferences.value = original }
})

test('common views reference valid translated labels', () => {
  for (const file of ['App.vue', 'views/Workbench.vue', 'views/Jobs.vue', 'views/JobDetail.vue', 'views/Dashboard.vue']) {
    const source = readFileSync(new URL('../src/' + file, import.meta.url), 'utf8')
    for (const match of source.matchAll(/\btr\('([^']+)'\)/g)) {
      assert.ok(Object.hasOwn(messages, match[1].replaceAll('\\\\', '\\')), file + ' ' + match[1])
    }
  }
})

test('only System settings hosts the language control', () => {
  const proto = readFileSync(new URL('../../docs/产品批处理交互原型.html', import.meta.url), 'utf8')
  assert.doesNotMatch(proto, /id="lang"|\$\('lang'\)/)
  assert.match(proto, /id="language"/)
  const app = readFileSync(new URL('../src/App.vue', import.meta.url), 'utf8')
  assert.match(app, /<SystemSettings\b/)
  assert.doesNotMatch(app, /id="ui-language"/)
})
