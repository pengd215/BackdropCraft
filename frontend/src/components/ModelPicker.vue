<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { tr, errorText, t } from '../i18n'
import { asError, capabilities, connection, queue, query, request, runtimeReady, unresolvedWrites, useCommand, refreshSystem } from '../api'
import { options, preferredModel, progressLabel, type Catalog } from '../model_setup'
import type { CloudCredentials, ModelName } from '../types'
import ErrorNotice from './ErrorNotice.vue'

type ProviderId = 'fal' | 'photoroom'
type Selection = ModelName | ProviderId
const PROVIDERS: readonly ProviderId[] = ['fal', 'photoroom']
const providerTitle = (id: ProviderId) => id === 'fal' ? 'fal.ai · BiRefNet v2' : 'Photoroom'
const providerDetail = (id: ProviderId) => id === 'fal'
  ? t('云端 BiRefNet，使用你自己的 fal.ai API Key，按量计费。', 'Cloud BiRefNet using your own fal.ai API key; pay per use.')
  : t('商品图抠图，使用你自己的 Photoroom API Key，按张计费。', 'Product cutout using your own Photoroom API key; pay per image.')

const dialog = ref<HTMLDialogElement>()
const catalog = ref<Catalog>()
const selected = ref<Selection>('u2net')
const directory = ref('')
const accepted = ref(false)
const scanning = ref(false)
const error = ref('')
const pending = ref('')
const command = useCommand()
const state = computed(() => capabilities.value!.model_setup!)
const activeLocalId = computed(() => options.find(m => capabilities.value?.runtime.model_id?.startsWith(m.id + '-'))?.id)
const activeEngine = computed(() => capabilities.value?.runtime.active_engine || 'local')
const isLocal = computed(() => selected.value !== 'fal' && selected.value !== 'photoroom')
const localSelection = computed<ModelName>(() => isLocal.value ? selected.value as ModelName : 'u2net')
const providerId = computed<ProviderId | null>(() => isLocal.value ? null : selected.value as ProviderId)
const installed = computed(() => catalog.value?.installed[localSelection.value])
const localCurrent = computed(() => isLocal.value && activeEngine.value === 'local' && selected.value === activeLocalId.value && runtimeReady.value)
const cloud = ref<CloudCredentials>()
const cloudKey = ref('')
const cloudMessage = ref('')
const cloudError = ref('')
const cloudLoading = ref(false)
const providerInfo = computed(() => cloud.value?.providers.find(item => item.id === providerId.value))
const configured = computed(() => !!providerInfo.value?.configured)
const externalCurrent = computed(() => !isLocal.value && activeEngine.value === selected.value)
const status = computed(() => state.value.purpose && state.value.purpose !== 'models' ? '' : progressLabel(state.value))
const busy = computed(() => !!status.value || !!pending.value || command.locked.value || scanning.value || cloudLoading.value)
const blocked = computed(() => !!queue.value?.active_job_id || (!!queue.value?.queued_count && queue.value.dispatch_state !== 'recovery_required'))
const allow = computed(() => !busy.value && !blocked.value && !unresolvedWrites.size)
const title = computed(() => state.value.prompt ? '选择抠图模式' : '模型设置')
const notice = ref('')
const canTest = computed(() => !cloudLoading.value && connection.authorized && (!!cloudKey.value.trim() || configured.value))
const canClear = computed(() => !cloudLoading.value && connection.authorized)
const canEnable = computed(() => !busy.value && !blocked.value && !unresolvedWrites.size && connection.authorized && (configured.value || !!cloudKey.value.trim()))
let scanId = 0
let submittedAt = 0

async function loadCloud() {
  try {
    cloud.value = await request<CloudCredentials>('/cloud-credentials')
  } catch (cause) {
    cloudError.value = errorText(asError(cause))
  }
  return cloud.value
}

async function scan(folder = '', chooseActive = false) {
  const id = ++scanId
  scanning.value = true
  accepted.value = false
  error.value = ''
  try {
    const [result, cred] = await Promise.all([
      request<Catalog>(query('/models', { directory: folder || undefined })),
      loadCloud(),
    ])
    if (id !== scanId) return
    const engine = activeEngine.value
    if (chooseActive && !folder && engine !== 'local' && cred?.providers.some(item => item.id === engine)) {
      selected.value = engine as ProviderId
    } else if (chooseActive || isLocal.value) {
      selected.value = preferredModel(result, activeLocalId.value)
    }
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
  cloudKey.value = ''
  cloudMessage.value = ''
  cloudError.value = ''
  if (!command.locked.value) command.error.value = null
  catalog.value = undefined
  cloud.value = undefined
  accepted.value = false
  void scan('', true)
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
watch(selected, () => { accepted.value = false; error.value = ''; cloudMessage.value = ''; cloudError.value = ''; cloudKey.value = '' })
watch([state, pending], ([next, operation]) => {
  if (!operation) return
  if (next.operation !== operation) {
    if (Date.now() - submittedAt > 5000) {
      pending.value = ''
      error.value = '设置已经更新，请重新检查当前模型。'
      if (dialog.value?.open) void scan('', false)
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
  if (!isLocal.value || !allow.value || (!history && (!catalog.value || !accepted.value))) return
  error.value = ''
  const choice = history ? { selection: null } : {
    selection: localSelection.value, directory: installed.value ?? null,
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

async function postJson<T>(path: string, data: unknown): Promise<T> {
  return request<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Idempotency-Key': crypto.randomUUID(), 'X-CSRF-Token': connection.csrf },
    body: JSON.stringify(data),
  })
}

async function testCloud() {
  if (!canTest.value || !providerId.value) return
  cloudLoading.value = true
  cloudMessage.value = ''
  cloudError.value = ''
  try {
    const result = await postJson<{ ok: boolean; latency_ms: number; credentials: CloudCredentials }>(
      '/cloud-credentials/test', { provider: providerId.value, api_key: cloudKey.value.trim() || null },
    )
    cloud.value = result.credentials
    cloudKey.value = ''
    cloudMessage.value = t('连接成功，已加密保存密钥。', 'Connected. The key is saved encrypted.') + ' · ' + result.latency_ms + ' ms'
    await refreshSystem()
  } catch (cause) {
    cloudError.value = errorText(asError(cause))
  } finally { cloudLoading.value = false }
}

async function clearCloud() {
  if (!canClear.value || !providerId.value) return
  cloudLoading.value = true
  cloudMessage.value = ''
  cloudError.value = ''
  const wasActive = activeEngine.value === providerId.value
  try {
    const result = await postJson<{ cleared: boolean; credentials: CloudCredentials }>(
      '/cloud-credentials/clear', { provider: providerId.value },
    )
    cloud.value = result.credentials
    cloudKey.value = ''
    cloudMessage.value = wasActive
      ? t('已清除密钥，并切回本机模型。', 'The key was removed and the model switched back to local.')
      : t('已清除该厂商的密钥。', 'The key for this provider was removed.')
    await refreshSystem()
  } catch (cause) {
    cloudError.value = errorText(asError(cause))
  } finally { cloudLoading.value = false }
}

async function enableExternal() {
  if (!providerId.value || !canEnable.value) return
  cloudLoading.value = true
  cloudMessage.value = ''
  cloudError.value = ''
  try {
    const key = cloudKey.value.trim()
    if (key || !configured.value) {
      const tested = await postJson<{ credentials: CloudCredentials }>(
        '/cloud-credentials/test', { provider: providerId.value, api_key: key },
      )
      cloud.value = tested.credentials
      cloudKey.value = ''
    }
    await postJson('/models/active', { engine: providerId.value })
    await refreshSystem()
    notice.value = t('已启用 ', 'Enabled ') + providerTitle(providerId.value)
    window.setTimeout(() => { notice.value = '' }, 4000)
    dialog.value?.close()
  } catch (cause) {
    cloudError.value = errorText(asError(cause))
  } finally { cloudLoading.value = false }
}
</script>

<template>
  <div class="model-entry">
    <span v-if="notice" :class="error ? 'failure' : 'success-text'" role="status">{{ tr(notice) }}</span>
    <button type="button" class="model-button" aria-haspopup="dialog" @click="open">
      <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="m3 7 9-4 9 4-9 4zM3 12l9 4 9-4M3 17l9 4 9-4"/></svg>
      <span v-if="status">{{ tr('正在设置') }}</span><span v-else-if="activeEngine === 'local' && activeLocalId">{{ tr(options.find(m => m.id === activeLocalId)?.title || '') }}</span><span v-else-if="activeEngine !== 'local'">{{ activeEngine === 'fal' ? 'fal.ai' : 'Photoroom' }}</span>{{ tr('模型设置') }}
    </button>
    <dialog ref="dialog" aria-labelledby="model-title" @cancel.prevent="close">
      <div class="model-body">
        <div class="model-head">
          <div><h2 id="model-title" autofocus tabindex="-1">{{ tr(title) }}</h2><p>{{ tr('默认在本机处理；外部 API 模型由你提供密钥，启用后图片会离开本机。') }}</p></div>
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
          <h3 class="group-title">{{ tr('本机模型') }}</h3>
          <div class="choices" role="group" :aria-label="tr('本机模型')">
            <button v-for="item in options" :key="item.id" class="choice" :disabled="scanning || cloudLoading"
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
              <span class="availability" :class="{ ready: catalog?.installed[item.id] }">{{ scanning ? tr('正在检测…') : !catalog ? tr('未检测') : activeEngine === 'local' && activeLocalId === item.id && runtimeReady ? tr('当前使用') : catalog.installed[item.id] ? tr('本机已校验') : tr('需要下载') }}</span>
            </button>
          </div>
          <h3 class="group-title">{{ tr('外部 API 模型（自带密钥）') }}</h3>
          <p class="group-note">{{ tr('使用你自己的 API Key；启用后图片会离开本机并发送给所选厂商，由用户自行承担厂商条款、费用与额度。') }}</p>
          <div class="choices external" role="group" :aria-label="tr('外部 API 模型')">
            <button v-for="id in PROVIDERS" :key="id" class="choice" :disabled="scanning || cloudLoading"
              :aria-pressed="selected === id" @click="selected = id">
              <span class="choice-head">
                <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M7 18a5 5 0 0 1-.8-9.9 6 6 0 0 1 11.6 1.4A4.2 4.2 0 0 1 17.5 18z"/>
                </svg>
                <strong>{{ providerTitle(id) }}</strong><span class="dot"></span>
              </span>
              <span class="description">{{ providerDetail(id) }}</span>
              <small>{{ cloud?.providers.find(item => item.id === id)?.estimate || tr('外部 API · 按量计费') }}</small>
              <span class="availability" :class="{ ready: cloud?.providers.find(item => item.id === id)?.configured }">{{ activeEngine === id ? tr('当前使用') : cloud?.providers.find(item => item.id === id)?.configured ? tr('已配置 · ****') + (cloud?.providers.find(item => item.id === id)?.last4 || '') : tr('需要密钥') }}</span>
            </button>
          </div>

          <section v-if="!isLocal" class="cloud-panel" aria-live="polite">
            <p class="privacy">{{ t('启用后图片会离开本机，发送给你选择的 fal.ai 或 Photoroom；由用户自行承担厂商条款、费用与额度。API Key 使用 Windows DPAPI 加密保存在本机，不会上传到 BackdropCraft；仅使用外部模型时上传原图。', 'When enabled, images leave this computer and are sent to fal.ai or Photoroom that you choose; provider terms, fees and quotas are your responsibility. The API key is stored locally encrypted with Windows DPAPI and is never sent to BackdropCraft. Only external-model plans upload the original image.') }}</p>
            <p class="cloud-state" role="status">
              <template v-if="providerInfo">{{ configured ? t('已保存密钥', 'Key saved') + ' · ****' + (providerInfo.last4 || '') : t('尚未配置', 'Not configured') }}</template>
              <span v-if="providerInfo?.estimate" class="muted"> · {{ providerInfo.estimate }}</span>
            </p>
            <label for="model-cloud-key">API Key</label>
            <input id="model-cloud-key" v-model="cloudKey" type="password" autocomplete="new-password" spellcheck="false" :disabled="cloudLoading || !connection.authorized"
              :placeholder="configured ? t('已保存，输入新 Key 可替换', 'Saved; enter a new key to replace') : t('粘贴厂商控制台生成的 API Key', 'Paste the API key from the provider console')" />
            <div class="cloud-actions">
              <button type="button" :disabled="!canTest" @click="testCloud">{{ cloudLoading ? tr('正在测试…') : tr('测试连接') }}</button>
              <button type="button" :disabled="!canClear" @click="clearCloud">{{ tr('清除密钥') }}</button>
            </div>
            <p class="muted test-note">{{ t('测试连接会向厂商发送一张 256×256 测试图，可能产生少量费用；成功后加密保存该密钥。', 'Testing sends a 256×256 test image to the provider and may cost a small amount; a successful key is saved encrypted.') }}</p>
            <p v-if="cloudMessage" class="success-text" role="status">{{ cloudMessage }}</p>
            <p v-if="cloudError" class="failure" role="alert">{{ cloudError }}</p>
          </section>

          <template v-if="isLocal">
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
            <template v-else-if="catalog && !localCurrent">
              <p v-if="!installed" class="source">{{ tr('将从 GitHub 的 rembg 发布页下载') }} {{ localSelection }}{{ tr('.onnx，校验后启用。') }}</p>
              <label class="confirm"><input type="checkbox" v-model="accepted" :disabled="scanning" />
                <span>{{ tr('我了解模型为实验版本，转换来源尚未完整核验，抠图效果需自行检查。启用后将记住本次选择。') }}</span>
              </label>
            </template>
            <p v-if="error" role="alert" class="failure">{{ tr(error) }}</p>
          </template>
          <div class="model-actions">
            <template v-if="isLocal">
              <button class="quiet" :disabled="!allow" @click="apply(true)">{{ tr('仅查看历史') }}</button>
              <button v-if="localCurrent" class="primary" @click="close">{{ tr('返回工作台') }}</button>
              <button v-else-if="!catalog && !scanning" @click="scan('', false)">{{ tr('重新检测') }}</button>
              <button v-else class="primary" :disabled="!allow || !accepted" @click="apply()">{{ scanning ? tr('正在检测…') : installed ? tr('启用模型') : tr('下载并启用') }}</button>
            </template>
            <template v-else>
              <button class="quiet" :disabled="command.busy.value" @click="close">{{ tr('返回工作台') }}</button>
              <button v-if="externalCurrent" class="primary" @click="close">{{ tr('当前使用') }}</button>
              <button v-else class="primary" :disabled="!canEnable" @click="enableExternal">{{ cloudLoading ? tr('正在连接…') : (configured && !cloudKey.trim()) ? tr('启用模型') : tr('测试并启用') }}</button>
            </template>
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
dialog { margin: auto; width: min(620px, 94vw); max-height: 92dvh; overflow: auto; padding: 0; border: none; border-radius: 16px; color: var(--ink); box-shadow: 0 24px 80px #10235233; }
dialog::backdrop { background: #101f3970; backdrop-filter: blur(3px); }
.model-body { padding: 28px 30px 24px; }
.model-head, .model-actions, .choice-head, .confirm, .folder-row, .cloud-actions { display: flex; gap: 10px; }
.model-head, .model-actions { justify-content: space-between; }
h2:focus { outline: none; }
h2 { font-size: 22px; margin-bottom: 4px; }
.model-head p, .description, .source, .confirm, .directory, .transfer small, .group-note, .test-note { font-size: 13px; color: var(--muted); }
.group-title { margin: 18px 0 8px; font-size: 14px; }
.group-note { margin: 0 0 10px; line-height: 1.5; }
.dismiss { font-size: 24px; color: var(--muted); align-self: flex-start; padding: 0; width: 32px; }
.choices { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; }
.choice { text-align: left; display: grid; gap: 8px; padding: 13px 14px; border-radius: 12px; border: 1px solid var(--line); background: #fff; }
.choice[aria-pressed="true"] { border-color: var(--blue); box-shadow: 0 0 0 1px var(--blue); }
.choice-head { align-items: center; }
.choice-head svg { color: var(--blue); }
.choice-head strong { font-size: 14px; }
.choice-head .dot { margin-left: auto; width: 8px; height: 8px; border-radius: 50%; background: var(--line); }
.choice[aria-pressed="true"] .dot { background: var(--blue); }
.description { line-height: 1.5; }
.choice small { color: var(--muted); font-size: 11px; }
.availability { font-size: 12px; color: var(--muted); }
.availability.ready { color: var(--blue); font-weight: 600; }
.cloud-panel { margin-top: 14px; padding: 14px; border-radius: 12px; background: #f6f9ff; border: 1px solid #dbe6fb; }
.privacy { margin: 0 0 10px; padding: 10px 12px; background: #fff7e8; border: 1px solid #f0d39b; border-radius: 9px; color: #6b4a12; font-size: 12.5px; line-height: 1.55; }
.cloud-panel label { font-size: 13px; font-weight: 600; margin: 8px 0 6px; }
.cloud-state { margin: 0 0 6px; font-size: 13px; }
.cloud-actions { margin-top: 10px; flex-wrap: wrap; }
.cloud-actions button { min-width: 104px; }
.test-note { margin: 8px 0 0; line-height: 1.5; }
.success-text { color: var(--blue); font-size: 13px; }
.failure { color: var(--danger); font-size: 13px; }
.model-actions { margin-top: 16px; align-items: center; }
.model-actions .quiet:first-child { margin-right: auto; }
</style>
