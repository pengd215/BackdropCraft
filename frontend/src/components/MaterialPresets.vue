<script setup lang="ts">
import { tr, t, errorText } from '../i18n'
import { onMounted, ref, shallowRef } from 'vue'
import { asError, id, request, useCommand } from '../api'
import { assets } from '../assetStore'
import { label } from '../format'
import type { Asset, Materials } from '../types'
import ErrorNotice from './ErrorNotice.vue'

type Preset = { id: string; name: string; globals: Materials; ratio: string }
const props = defineProps<{ materials: Materials; ratio: string; disabled: boolean; incomplete: boolean }>()
const emit = defineEmits<{ apply: [materials: Materials, ratio: string]; busy: [busy: boolean] }>()
const rows = shallowRef<Preset[]>([])
const dialog = ref<HTMLDialogElement>()
const name = ref('')
const message = ref('')
const failure = ref('')
const reading = ref(false)
const command = useCommand()
async function load() {
  try { rows.value = await request<Preset[]>('/presets') }
  catch (e) { failure.value = errorText(asError(e)) }
}
onMounted(load)
async function open() {
  failure.value = ''; message.value = ''; name.value = ''
  dialog.value?.showModal()
  reading.value = true
  await load()
  reading.value = false
}
async function save() {
  if (props.incomplete || !name.value.trim() || props.disabled) return
  failure.value = ''
  await command.execute<Preset>('/presets', { name: name.value.trim(), globals: props.materials, ratio: props.ratio }, async item => {
    name.value = ''
    message.value = t('已保存「' + item.name + '」', 'Saved “' + item.name + '”')
    await load()
  })
}
async function apply(item: Preset) {
  if (props.disabled || reading.value) return
  reading.value = true; emit('busy', true); failure.value = ''
  try {
    const refs = Object.values(item.globals).filter(value => value && 'asset_id' in value)
    const results = await Promise.all(refs.map(value => request<Asset>('/assets/' + id(value.asset_id))))
    for (const asset of results) assets[asset.asset_id] = asset
    emit('apply', structuredClone(item.globals), item.ratio)
    dialog.value?.close()
  } catch { failure.value = '无法读取方案素材，请检查本机连接或重新导入。当前配置已保留。' }
  finally { reading.value = false; emit('busy', false) }
}
async function remove(item: Preset) {
  if (!window.confirm(t('删除方案「' + item.name + '」？已处理的图片和历史任务将保留。', 'Delete “' + item.name + '”? Previous jobs and outputs will be kept.'))) return
  await command.execute('/presets/' + id(item.id) + '/remove', {}, async () => {
    message.value = '方案已删除'
    await load()
  })
}
</script>
<template>
  <button class="presets" :disabled="disabled && !command.retryable.value" @click="open">
    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M6 3h12v18l-6-4-6 4z" stroke-linejoin="round"/></svg>
    {{ tr('常用方案') }}<span v-if="rows.length">{{ rows.length }}</span>
  </button>
  <dialog ref="dialog" aria-labelledby="presets-title" @cancel="(reading || command.busy.value) && $event.preventDefault()">
    <div class="split"><h2 id="presets-title">{{ tr('常用方案') }}</h2><button class="quiet" :aria-label="tr('关闭方案')" :disabled="reading || command.busy.value" @click="dialog?.close()">×</button></div>
    <p class="muted">{{ tr('保存全局背景、Logo、水印和画布比例。应用时保留当前图片、目录与子目录规则。') }}</p>
    <form @submit.prevent="save"><input v-model="name" maxlength="40" :aria-label="tr('方案名称')" :placeholder="tr('方案名称，例如 店铺白底主图')" :disabled="reading || disabled" />
      <button class="primary" :disabled="!name.trim() || incomplete || disabled || reading">{{ tr('保存当前方案') }}</button></form>
    <p v-if="incomplete" class="muted">{{ tr('请先补齐素材和颜色，再保存。') }}</p>
    <ErrorNotice :error="command.error.value" :retry="command.retryable.value" :busy="command.busy.value" @retry="command.retry" />
    <p v-if="failure" class="notice danger" role="alert">{{ tr(failure) }}</p>
    <p v-else-if="message" role="status">{{ tr(message) }}</p>
    <p v-if="!rows.length" class="empty-inline">{{ reading ? tr('正在读取…') : tr('还没有方案，保存后可在下次启动时复用。') }}</p>
    <div v-for="item in rows" :key="item.id" class="preset-row">
      <div class="min-zero path"><strong>{{ item.name }}</strong><small>{{ item.globals.background.kind === 'solid' ? item.globals.background.color : tr('图片背景') }}{{ item.globals.logo ? ' · Logo' : '' }}{{ item.globals.watermark ? tr(' · 水印') : '' }} · {{ label(item.ratio) }}</small></div>
      <button :disabled="reading || disabled" @click="apply(item)">{{ tr('应用') }}</button>
      <button class="quiet" :disabled="reading || disabled" @click="remove(item)">{{ tr('删除') }}</button>
    </div>
  </dialog>
</template>
<style scoped>
.presets { gap: 7px; border-color: var(--line); }
.presets svg { color: var(--blue); }
.presets span { color: var(--blue); background: #edf2ff; padding: 0 6px; border-radius: 5px; }
dialog { border: 0; border-radius: 16px; color: var(--ink); width: min(94vw, 510px); padding: 24px; margin: auto; }
dialog::backdrop { background: #15264a70; backdrop-filter: blur(3px); }
.split button { font-size: 22px; }
form, .preset-row { display: flex; align-items: center; gap: 8px; }
form { margin: 18px 0; }
.preset-row { border-top: 1px solid var(--line); padding: 12px 0; }
.preset-row div { flex: 1; }
small { display: block; color: var(--muted); }
button { flex-shrink: 0; }
@media(max-width: 450px) { dialog { padding: 14px; } form { flex-wrap: wrap; } }
</style>
