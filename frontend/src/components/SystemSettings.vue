<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { asError, connection, request, unresolvedWrites, useCommand } from '../api'
import { preferences, t, type Preferences } from '../i18n'
import type { ApiErrorBody } from '../types'
import ErrorNotice from './ErrorNotice.vue'
import { openOnboarding, resetOnboarding } from '../onboarding'
import SoftwareUpdates from './SoftwareUpdates.vue'

const dialog = ref<HTMLDialogElement>()
const available = ref(false)
const draft = ref<Preferences>({ ...preferences.value })
const command = useCommand()
const loading = ref(false)
const failure = ref<ApiErrorBody>()
const disabled = computed(() => loading.value || command.locked.value || unresolvedWrites.size > 0)
let version = 0

async function load() {
  if (!connection.authorized || command.locked.value) return
  const id = ++version
  loading.value = true
  failure.value = undefined
  try {
    const result = await request<Preferences>('/preferences')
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
function showGuide() {
  resetOnboarding()
  dialog.value?.close()
  openOnboarding()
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
        <div class="guide-row">
          <div><strong>{{ t('新手引导', 'Getting started') }}</strong><div class="muted">{{ t('首次进入工作台时自动显示，可随时重新查看。', 'Shown automatically on first entry to the workbench; reopen it anytime.') }}</div></div>
          <button type="button" @click="showGuide">{{ t('重新查看', 'Show again') }}</button>
        </div>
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
dialog { width: min(94vw, 430px); padding: 24px; margin: auto; border: none; border-radius: 16px; color: var(--ink); }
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
.guide-row { border-top: 1px solid var(--line); margin-top: 16px; padding-top: 16px; display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.guide-row .muted { font-size: 12px; margin-top: 2px; }
.guide-row button { flex-shrink: 0; }
.actions { margin-top: 24px; justify-content: flex-end; }
.actions button { min-width: 86px; }
</style>
