<script setup lang="ts">
import { tr, errorText } from '../i18n'
import { computed, onMounted, ref, watch } from 'vue'
import { asError, capabilities, connection, queue, query, request, runtimeReady, unresolvedWrites, useCommand } from '../api'
import { options, preferredModel, progressLabel, type Catalog } from '../model_setup'
import type { ModelName } from '../types'
import ErrorNotice from './ErrorNotice.vue'

const dialog = ref<HTMLDialogElement>()
const catalog = ref<Catalog>()
const selected = ref<ModelName>('u2net')
const directory = ref('')
const accepted = ref(false)
const scanning = ref(false)
const error = ref('')
const pending = ref('')
const command = useCommand()
const state = computed(() => capabilities.value!.model_setup!)
const active = computed(() => options.find(m => capabilities.value?.runtime.model_id?.startsWith(m.id + '-')))
const status = computed(() => state.value.purpose && state.value.purpose !== 'models' ? '' : progressLabel(state.value))
const busy = computed(() => !!status.value || !!pending.value || command.locked.value || scanning.value)
const blocked = computed(() => !!queue.value?.active_job_id || (!!queue.value?.queued_count && queue.value.dispatch_state !== 'recovery_required'))
const installed = computed(() => catalog.value?.installed[selected.value])
const current = computed(() => selected.value === active.value?.id && runtimeReady.value)
const allow = computed(() => !busy.value && !blocked.value && !unresolvedWrites.size)
const title = computed(() => state.value.prompt ? '选择抠图模式' : '模型设置')
const notice = ref('')
let scanId = 0
let submittedAt = 0

async function scan(folder = '') {
  const id = ++scanId
  scanning.value = true
  accepted.value = false
  error.value = ''
  try {
    const result = await request<Catalog>(query('/models', { directory: folder || undefined }))
    if (id !== scanId) return
    selected.value = preferredModel(result, active.value?.id)
    catalog.value = folder && catalog.value
      ? { ...result, installed: { ...catalog.value.installed, ...result.installed } } : result
  } catch (cause) {
    if (id === scanId) error.value = errorText(asError(cause))
  } finally { if (id === scanId) scanning.value = false }
}
function open() {
  if (!dialog.value || dialog.value.open) return
  dialog.value.showModal()
  notice.value = ''
  directory.value = ''
  if (!command.locked.value) command.error.value = null
  catalog.value = undefined
  void scan()
}
function close() {
  if (command.busy.value) return
  dialog.value?.close()
  scanId++
  scanning.value = false
  accepted.value = false
}
onMounted(() => { if (state.value.prompt) open() })
watch(() => connection.authorized, allowed => {
  if (!allowed) dialog.value?.close()
  else if (command.locked.value) open()
})
watch(selected, () => { accepted.value = false; error.value = '' })
watch([state, pending], ([next, operation]) => {
  if (!operation) return
  if (next.operation !== operation) {
    if (Date.now() - submittedAt > 5000) {
      pending.value = ''
      error.value = '设置已经更新，请重新检查当前模型。'
      if (dialog.value?.open) void scan()
    }
    return
  }
  if (progressLabel(next)) return
  pending.value = ''
  accepted.value = false
  if (next.phase === 'browsed') {
    if (next.directory && dialog.value?.open) {
      directory.value = next.directory
      void scan(next.directory)
    }
  } else if (next.phase === 'done') {
    close()
    notice.value = next.selection ? tr('已启用') + tr(options.find(m => m.id === next.selection)?.title || '') : '已切换到仅查看历史'
    window.setTimeout(() => { notice.value = '' }, 4000)
  } else {
    error.value = next.message ? errorText({ code: 'MODEL_SETUP_FAILED', message: next.message }) : tr('设置没有完成，请重试。')
    if (!dialog.value?.open) {
      notice.value = error.value
      window.setTimeout(() => { notice.value = '' }, 5000)
    }
  }
})

async function apply(history = false) {
  if (!allow.value || (!history && (!catalog.value || !accepted.value))) return
  error.value = ''
  const choice = history ? { selection: null } : {
    selection: selected.value, directory: installed.value ?? null,
    acknowledge_experimental: accepted.value, download: !installed.value,
  }
  await command.execute('/models/choice', choice, track)
}
function track(result: { operation: string }) {
  submittedAt = Date.now()
  pending.value = result.operation
}
async function browse() {
  await command.execute('/models/browse', {}, track)
}
async function cancel() {
  await command.execute('/models/' + state.value.operation + '/cancel', {}, () => {})
}
</script>

<template>
  <div class="model-entry">
    <span v-if="notice" :class="error ? 'failure' : 'success-text'" role="status">{{ tr(notice) }}</span>
    <button type="button" class="model-button" aria-haspopup="dialog" @click="open">
      <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="m3 7 9-4 9 4-9 4zM3 12l9 4 9-4M3 17l9 4 9-4"/></svg>
      <span v-if="status">{{ tr('正在设置') }}</span><span v-else-if="active">{{ tr(active.title) }}</span>{{ tr('模型设置') }}
    </button>
    <dialog ref="dialog" aria-labelledby="model-title" @cancel.prevent="close">
      <div class="model-body">
        <div class="model-head">
          <div><h2 id="model-title" autofocus tabindex="-1">{{ tr(title) }}</h2><p>{{ tr('图片只在本机处理，稍后也可切换模式。') }}</p></div>
          <button class="quiet dismiss" :aria-label="tr('关闭模型设置')" @click="close" :disabled="command.busy.value">×</button>
        </div>
        <div v-if="status || pending" class="transfer" role="status">
          <strong>{{ tr(options.find(item => item.id === state.selection)?.title || '') }}</strong>
          <p>{{ status || tr('正在读取设置结果…') }}</p>
          <progress v-if="state.phase === 'downloading'" :aria-label="tr('模型下载进度')" :value="state.received" :max="state.total" />
          <progress v-else :aria-label="tr('正在应用设置')" />
          <button v-if="state.phase === 'downloading'" :disabled="command.locked.value" @click="cancel">{{ tr('取消下载') }}</button>
          <small>{{ tr('关闭此窗口后，设置会在后台继续。') }}</small>
        </div>
        <template v-else>
          <div class="choices" role="group" :aria-label="tr('抠图模式')">
            <button v-for="item in options" :key="item.id" class="choice" :disabled="scanning"
              :aria-pressed="selected === item.id" @click="selected = item.id">
              <span class="choice-head">
                <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
                  <path v-if="item.id !== 'u2netp'" d="M9 3H5a2 2 0 0 0-2 2v4m12-6h4a2 2 0 0 1 2 2v4M3 15v4a2 2 0 0 0 2 2h4m6 0h4a2 2 0 0 0 2-2v-4M12 7l1.5 3.5L17 12l-3.5 1.5L12 17l-1.5-3.5L7 12l3.5-1.5z"/>
                  <path v-else d="M14 2 4 14h7l-1 8 10-12h-7z"/>
                </svg>
                <strong>{{ tr(item.title) }}</strong><span class="dot"></span>
              </span>
              <span class="description">{{ tr(item.detail) }}</span>
              <small>{{ item.id }} · {{ item.size }}</small>
              <span class="availability" :class="{ ready: catalog?.installed[item.id] }">{{ scanning ? tr('正在检测…') : !catalog ? tr('未检测') : active?.id === item.id && runtimeReady ? tr('当前使用') : catalog.installed[item.id] ? tr('本机已校验') : tr('需要下载') }}</span>
            </button>
          </div>
          <details v-show="!scanning || !!catalog" class="directory" :open="!!directory">
            <summary>{{ tr('本机模型目录') }}</summary>
            <p class="path">{{ installed ? tr('已校验') : tr('安装位置') }} · {{ installed || catalog?.destination }}</p>
            <div class="folder-row">
              <input :aria-label="tr('本机模型文件夹')" v-model="directory" :placeholder="tr('粘贴其他模型文件夹的完整路径')" @keydown.enter.prevent="scan(directory.trim())" />
              <button v-if="catalog?.can_browse" :disabled="busy || !!unresolvedWrites.size" @click="browse">{{ tr('浏览…') }}</button>
              <button :disabled="scanning" @click="scan(directory.trim())">{{ tr('重新检测') }}</button>
            </div>
          </details>
          <p v-if="blocked" class="warning" role="status">{{ tr('任务正在处理或排队，请等队列清空后再切换。') }}</p>
          <template v-else-if="catalog && !current">
            <p v-if="!installed" class="source">{{ tr('将从 GitHub 的 rembg 发布页下载') }} {{ selected }}{{ tr('.onnx，校验后启用。') }}</p>
            <label class="confirm"><input type="checkbox" v-model="accepted" :disabled="scanning" />
              <span>{{ tr('我了解模型为实验版本，转换来源尚未完整核验，抠图效果需自行检查。启用后将记住本次选择。') }}</span>
            </label>
          </template>
          <p v-if="error" role="alert" class="failure">{{ tr(error) }}</p>
          <div class="model-actions">
            <button class="quiet" :disabled="!allow" @click="apply(true)">{{ tr('仅查看历史') }}</button>
            <button v-if="current" class="primary" @click="close">{{ tr('返回工作台') }}</button>
            <button v-else-if="!catalog && !scanning" @click="scan()">{{ tr('重新检测') }}</button>
            <button v-else class="primary" :disabled="!allow || !accepted" @click="apply()">{{ scanning ? tr('正在检测…') : installed ? tr('启用模型') : tr('下载并启用') }}</button>
          </div>
        </template>
        <ErrorNotice :error="command.error.value" :retry="command.retryable.value" :busy="command.busy.value" @retry="command.retry" />
      </div>
    </dialog>
  </div>
</template>

<style scoped>
.model-entry { margin-left: auto; display: flex; align-items: center; gap: 12px; }
.model-button { gap: 8px; border-color: var(--line); font-size: 13px; }
.model-button svg { color: var(--blue); }
.model-button span { padding-right: 8px; border-right: 1px solid var(--line); }
dialog { margin: auto; width: min(580px, 94vw); max-height: 92dvh; padding: 0; border: none; border-radius: 16px; color: var(--ink); box-shadow: 0 24px 80px #10235233; }
dialog::backdrop { background: #101f3970; backdrop-filter: blur(3px); }
.model-body { padding: 28px 30px 24px; }
.model-head, .model-actions, .choice-head, .confirm, .folder-row { display: flex; gap: 10px; }
.model-head, .model-actions { justify-content: space-between; }
h2:focus { outline: none; }
h2 { font-size: 22px; margin-bottom: 4px; }
.model-head p, .description, .source, .confirm, .directory, .transfer small { font-size: 13px; color: var(--muted); }
.dismiss { font-size: 24px; color: var(--muted); align-self: flex-start; padding: 0; width: 32px; }
.choices { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin: 22px 0 12px; }
.choice { display: flex; align-items: flex-start; flex-direction: column; gap: 9px; padding: 18px; border: 1px solid var(--line); border-radius: 12px; text-align: left; }
.choice[aria-pressed=true] { background: #f3f6ff; border-color: var(--blue); box-shadow: inset 0 0 0 1px var(--blue); }
.choice-head { align-items: center; width: 100%; font-size: 17px; }
.choice-head svg { color: var(--blue); }
.dot { margin-left: auto; width: 16px; height: 16px; border: 1px solid #98a6b7; border-radius: 50%; }
[aria-pressed=true] .dot { border: 5px solid var(--blue); }
.choice small { margin-top: auto; color: var(--muted); }
.availability { background: #eef0f5; padding: 2px 8px; border-radius: 5px; font-size: 12px; }
.ready, .success-text { color: var(--success); }
.ready { background: #e0f3ea; }
.folder-row { align-items: center; margin-bottom: 14px; }
.folder-row button { flex-shrink: 0; }
.confirm { margin-top: 12px; cursor: pointer; }
.source, .warning, .failure { margin-top: 12px; }
.failure { color: var(--danger); }
.warning { color: var(--warning); }
.model-actions { margin-top: 22px; padding-top: 18px; border-top: 1px solid var(--line); }
.model-actions .primary { padding: 9px 24px; }
.transfer { margin-top: 24px; background: var(--base); border-radius: 12px; padding: 20px; }
.transfer small { display: block; margin-top: 12px; }
@media (max-width: 690px) {
  .model-body { padding: 20px; }
  .choices { grid-template-columns: 1fr; gap: 8px; margin-top: 12px; }
  .choice { padding: 12px; gap: 6px; display: grid; grid-template-columns: 1fr auto; }
  .choice-head, .description { grid-column: 1 / -1; }
  .folder-row { flex-wrap: wrap; }
  .model-button span, .success-text { display: none; }
  .model-button { white-space: nowrap; }
}
</style>
