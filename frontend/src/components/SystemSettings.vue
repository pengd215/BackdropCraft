<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { asError, connection, refreshSystem, request, unresolvedWrites, useCommand } from '../api'
import { errorText, preferences, t, type Preferences } from '../i18n'
import type { ApiErrorBody, CloudCredentials } from '../types'
import ErrorNotice from './ErrorNotice.vue'
import SoftwareUpdates from './SoftwareUpdates.vue'

type ProviderId = 'fal' | 'photoroom'
const dialog = ref<HTMLDialogElement>()
const available = ref(false)
const draft = ref<Preferences>({ ...preferences.value })
const command = useCommand()
const loading = ref(false)
const failure = ref<ApiErrorBody>()
const disabled = computed(() => loading.value || command.locked.value || unresolvedWrites.size > 0)
const cloud = ref<CloudCredentials>()
const cloudProvider = ref<ProviderId>('fal')
const cloudKey = ref('')
const cloudMessage = ref('')
const cloudLoading = ref(false)
const cloudFailure = ref<ApiErrorBody>()
const cloudInfo = computed(() => cloud.value?.providers.find(item => item.id === cloudProvider.value))
const cloudConfigured = computed(() => !!cloudInfo.value?.configured)
const cloudLocked = computed(() => cloudLoading.value || command.locked.value || !connection.authorized || unresolvedWrites.size > 0)
let version = 0

async function loadCloud() {
  try {
    cloud.value = await request<CloudCredentials>('/cloud-credentials')
    cloudFailure.value = undefined
  } catch (error) {
    cloudFailure.value = asError(error)
  }
}

async function load() {
  if (!connection.authorized || command.locked.value) return
  const id = ++version
  loading.value = true
  failure.value = undefined
  try {
    const [result] = await Promise.all([request<Preferences>('/preferences'), loadCloud()])
    if (version === id) {
      preferences.value = result
      draft.value = { ...result }
    }
  } catch (error) {
    if (version === id) failure.value = asError(error)
  } finally {
    if (version === id) loading.value = false
  }
}
watch(() => connection.authorized, authorized => {
  if (!authorized) {
    version++
    dialog.value?.close()
  } else if (command.locked.value) dialog.value?.showModal()
  else void load()
}, { immediate: true })
watch(cloudProvider, () => {
  cloudKey.value = ''
  cloudMessage.value = ''
  cloudFailure.value = undefined
})

function open() {
  if (!command.locked.value) {
    command.error.value = null
    draft.value = { ...preferences.value }
    void load()
  }
  dialog.value?.showModal()
}
function close() {
  if (!command.busy.value) dialog.value?.close()
}
async function save() {
  if (disabled.value || failure.value) return
  await command.execute<Preferences>('/preferences', draft.value, saved => {
    preferences.value = saved
    dialog.value?.close()
  })
}
async function testCloud() {
  if (cloudLocked.value || (!cloudKey.value.trim() && !cloudConfigured.value)) return
  cloudLoading.value = true
  cloudMessage.value = ''
  cloudFailure.value = undefined
  command.error.value = null
  try {
    await command.execute<{ ok: boolean; provider: string; latency_ms: number; credentials: CloudCredentials }>(
      '/cloud-credentials/test',
      { provider: cloudProvider.value, api_key: cloudKey.value.trim() || null },
      async result => {
        cloud.value = result.credentials
        cloudKey.value = ''
        cloudMessage.value = t('连接成功，已加密保存密钥。', 'Connected. The key is saved encrypted.') + ' · ' + result.latency_ms + ' ms'
        await refreshSystem()
      },
    )
  } finally {
    cloudLoading.value = false
  }
}
async function clearCloud() {
  if (cloudLocked.value || !cloudConfigured.value) return
  cloudLoading.value = true
  cloudMessage.value = ''
  cloudFailure.value = undefined
  command.error.value = null
  try {
    await command.execute<{ cleared: boolean; credentials: CloudCredentials }>(
      '/cloud-credentials/clear',
      { provider: cloudProvider.value },
      async result => {
        cloud.value = result.credentials
        cloudKey.value = ''
        cloudMessage.value = t('已清除该厂商的密钥。', 'The key for this provider was removed.')
        await refreshSystem()
      },
    )
  } finally {
    cloudLoading.value = false
  }
}
</script>

<template>
  <div class="system-settings">
    <button class="settings-button" type="button" aria-haspopup="dialog" @click="open">
      <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true">
        <path d="M3 7h6m6 0h6M3 17h10m6 0h2"/><circle cx="12" cy="7" r="3"/><circle cx="16" cy="17" r="3"/>
      </svg>
      {{ t('系统设置', 'Settings') }}
      <span v-if="command.retryable.value || failure" class="warning">!</span>
      <span v-else-if="available" class="update-dot" role="img" :aria-label="t('有新版本', 'Update available')"></span>
    </button>
    <dialog ref="dialog" aria-labelledby="preferences-title" @cancel.prevent="close">
      <div>
        <div class="split">
          <h2 id="preferences-title">{{ t('系统设置', 'Settings') }}</h2>
          <button class="quiet dismiss" type="button" :aria-label="t('关闭系统设置', 'Close settings')" :disabled="command.busy.value" @click="close">×</button>
        </div>
        <label for="ui-language">{{ t('界面语言 · Language', 'Language · 界面语言') }}</label>
        <select id="ui-language" v-model="draft.language" :disabled="disabled || !!failure">
          <option value="zh-CN">简体中文</option>
          <option value="en">English</option>
        </select>
        <label class="switch-row" for="single-priority">
          <span>{{ t('单图优先', 'Prioritize single images') }}</span>
          <input id="single-priority" type="checkbox" role="switch" v-model="draft.single_priority" :disabled="disabled || !!failure" aria-describedby="priority-note" />
        </label>
        <p id="priority-note" class="muted">{{ draft.single_priority
          ? t('批量处理时，当前图片完成后先处理单图，再自动继续批量。', 'After the current image finishes, process queued single images, then resume the batch.')
          : t('按提交顺序处理，单图会等当前批量任务结束。', 'Process jobs in submission order. Single images wait for the current batch to finish.') }}</p>
        <section class="cloud-settings" aria-labelledby="cloud-title">
          <div class="split cloud-head">
            <strong id="cloud-title">{{ t('外部抠图 API（自带密钥）', 'External cutout API (bring your own key)') }}</strong>
            <span class="tag">{{ t('可选', 'Optional') }}</span>
          </div>
          <p class="privacy">{{ t('启用后图片会离开本机，发送给你选择的 fal.ai 或 Photoroom；由用户自行承担厂商条款、费用与额度。API Key 使用 Windows DPAPI 加密保存在本机，不会上传到 BackdropCraft；仅选择外部引擎的计划会上传原图。', 'When enabled, images leave this computer and are sent to fal.ai or Photoroom that you choose; provider terms, fees and quotas are your responsibility. The API key is stored locally encrypted with Windows DPAPI and is never sent to BackdropCraft. Only plans that select an external engine upload the original image.') }}</p>
          <label for="cloud-provider">{{ t('服务商', 'Provider') }}</label>
          <select id="cloud-provider" v-model="cloudProvider" :disabled="cloudLocked">
            <option value="fal">fal.ai · BiRefNet v2</option>
            <option value="photoroom">Photoroom</option>
          </select>
          <p class="cloud-state" role="status">
            <template v-if="cloudInfo">{{ cloudConfigured ? t('已保存密钥', 'Key saved') + ' · ****' + (cloudInfo.last4 || '') : t('尚未配置', 'Not configured') }}</template>
            <span v-if="cloudInfo?.estimate" class="muted"> · {{ cloudInfo.estimate }}</span>
          </p>
          <label for="cloud-key">API Key</label>
          <input id="cloud-key" v-model="cloudKey" type="password" autocomplete="new-password" spellcheck="false" :disabled="cloudLocked"
            :placeholder="cloudConfigured ? t('已保存，输入新 Key 可替换', 'Saved; enter a new key to replace') : t('粘贴厂商控制台生成的 API Key', 'Paste the API key from the provider console')" />
          <div class="cloud-actions">
            <button type="button" :disabled="cloudLocked || (!cloudKey.trim() && !cloudConfigured)" @click="testCloud">{{ cloudLoading ? t('正在测试…', 'Testing…') : t('测试连接', 'Test connection') }}</button>
            <button type="button" :disabled="cloudLocked || !cloudConfigured" @click="clearCloud">{{ t('清除密钥', 'Clear key') }}</button>
          </div>
          <p class="muted test-note">{{ t('测试连接会向厂商发送一张 256×256 测试图，可能产生少量费用；成功后加密保存该密钥。', 'Testing sends a 256×256 test image to the provider and may cost a small amount; a successful key is saved encrypted.') }}</p>
          <p v-if="cloudMessage" class="cloud-message" role="status">{{ cloudMessage }}</p>
          <p v-if="cloudFailure" class="failure" role="alert">{{ errorText(cloudFailure) }}</p>
        </section>
        <SoftwareUpdates @available="available = $event" />
        <ErrorNotice :error="failure" />
        <button type="button" v-if="failure" @click="load">{{ t('重新读取设置', 'Reload settings') }}</button>
        <div v-if="command.error.value">
          <ErrorNotice :error="command.error.value" :busy="command.busy.value" :retry="command.retryable.value" @retry="command.retry" />
        </div>
        <div class="actions">
          <button type="button" :disabled="command.busy.value" @click="close">{{ t('取消', 'Cancel') }}</button>
          <button type="button" @click="save" class="primary" :disabled="disabled || !!failure">{{ command.busy.value ? t('正在保存…', 'Saving…') : t('应用', 'Apply') }}</button>
        </div>
      </div>
    </dialog>
  </div>
</template>

<style scoped>
.settings-button { gap: 6px; border-color: var(--line); font-size: 13px; white-space: nowrap; }
.settings-button svg { color: var(--blue); }
.warning { color: var(--danger); }
.update-dot { width: 7px; height: 7px; background: var(--blue); border-radius: 50%; }
dialog { width: min(94vw, 460px); max-height: 90dvh; overflow: auto; padding: 24px; margin: auto; border: none; border-radius: 16px; color: var(--ink); }
dialog::backdrop { background: #14204466; backdrop-filter: blur(3px); }
.dismiss { font-size: 22px; }
label { font-weight: 600; margin: 18px 0 6px; }
.switch-row { display: flex; align-items: center; justify-content: space-between; border-top: 1px solid var(--line); padding-top: 18px; cursor: pointer; }
.switch-row input { appearance: none; background: #8794a9; border-radius: 24px; width: 38px; height: 22px; margin: 0; padding: 3px; transition: background .15s; cursor: pointer; }
.switch-row input::before { content: ''; display: block; background: white; width: 16px; height: 16px; border-radius: 50%; transition: transform .18s; }
.switch-row input:checked { background: var(--blue); }
.switch-row input:checked::before { transform: translateX(16px); }
@media (forced-colors: active) { .switch-row input { appearance: auto; } .switch-row input::before { display: none; } }
p { font-size: 13px; margin-bottom: 14px; }
.actions { margin-top: 24px; justify-content: flex-end; }
.actions button { min-width: 86px; }
.cloud-settings { border-top: 1px solid var(--line); margin-top: 16px; padding-top: 16px; }
.cloud-head { align-items: center; }
.tag { font-size: 11px; color: var(--muted); border: 1px solid var(--line); border-radius: 999px; padding: 1px 8px; }
.privacy { margin-top: 8px; padding: 10px 12px; background: #fff7e8; border: 1px solid #f0d39b; border-radius: 9px; color: #6b4a12; line-height: 1.55; }
.cloud-state { margin: 8px 0 0; }
.cloud-actions { display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
.test-note { margin-top: 8px; font-size: 12px; line-height: 1.5; }
.cloud-message { color: var(--blue); margin-bottom: 0; }
.failure { color: var(--danger); margin: 8px 0 0; }
</style>
