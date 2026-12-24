<script setup lang="ts">
import { tr, t } from '../i18n'
import { computed, ref, useId, watch } from 'vue'
import { capabilities, useCommand } from '../api'
import { assets } from '../assetStore'
import type { Asset, AssetRef, Background, Role } from '../types'
import ErrorNotice from './ErrorNotice.vue'
import MediaPreview from './MediaPreview.vue'
const props = defineProps<{ role: Role; embedded?: boolean; modelValue: Background | AssetRef | null; disabled?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: Background | AssetRef | null]; busy: [value: boolean] }>()
const fieldId = useId()
const title = computed(() => ({ background: tr('背景'), logo: 'Logo', watermark: tr('水印') })[props.role])
const selection = computed(() => props.role === 'background' ? (props.modelValue as Background)?.kind || 'solid' : props.modelValue ? 'image' : 'none')
const assetId = computed(() => props.modelValue && 'asset_id' in props.modelValue ? props.modelValue.asset_id : '')
const asset = computed(() => assets[assetId.value])
const solid = computed(() => props.modelValue && 'color' in props.modelValue ? props.modelValue.color : '#FFFFFF')
const accept = computed(() => capabilities.value?.input_formats.map(format => format === 'jpeg' ? '.jpg,.jpeg' : `.${format}`).join(',') || '.png,.jpg,.jpeg,.bmp,.webp')
const command = useCommand()
watch(command.locked, value => emit('busy', value), { flush: 'sync' })
const dragging = ref(false)
const colors = ['#FFFFFF', '#F3F4F6', '#DFE9F4', '#E2F2E9', '#F8EBD7', '#F6DFE5', '#252B37']
function leave(event: DragEvent) {
  if (!(event.relatedTarget instanceof Node && (event.currentTarget as Element).contains(event.relatedTarget))) dragging.value = false
}
function select(value: string) {
  if (props.disabled || command.locked.value || value === selection.value) return
  emit('update:modelValue', value === 'none' ? null : value === 'solid' ? { kind: 'solid', color: '#FFFFFF' } : props.role === 'background' ? { kind: 'image', asset_id: '' } : { asset_id: '' })
}
function color(event: Event) { emit('update:modelValue', { kind: 'solid', color: (event.target as HTMLInputElement).value }) }
function choose(event: Event) {
  const input = event.target as HTMLInputElement
  void upload(input.files)
  input.value = ''
}
async function upload(files?: FileList | null) {
  dragging.value = false
  if (props.disabled || command.locked.value || !files?.length) return
  const file = files[0]!
  if (files.length !== 1) {
    command.error.value = { code: 'INVALID_REQUEST', message: '每次只能选择一张素材。' }
    return
  }
  if (capabilities.value && file.size > capabilities.value.limits.upload_bytes) {
    command.error.value = { code: 'UPLOAD_TOO_LARGE', message: `素材超出服务限制 ${Math.floor(capabilities.value.limits.upload_bytes / 1048576)} MB。` }; return
  }
  const data = new FormData(); data.append('file', file); data.append('role', props.role)
  await command.execute<Asset>('/assets', data, result => {
    assets[result.asset_id] = result
    emit('update:modelValue', props.role === 'background' ? { kind: 'image', asset_id: result.asset_id } : { asset_id: result.asset_id })
  })
}
</script>
<template>
  <div class="asset-field" :class="{ dragging }" @dragover.prevent="dragging = !disabled" @dragleave="leave" @drop.prevent="upload($event.dataTransfer?.files)">
    <div v-if="!embedded || role === 'background'" class="split">
      <strong>{{ embedded ? tr('背景类型') : title }}</strong>
      <div v-if="role === 'background'" class="segmented slide-choice" :aria-label="tr('背景类型')">
        <button v-for="kind in ['solid','image']" :key="kind" :disabled="disabled" :class="{selected: selection === kind}" :aria-pressed="selection === kind" @click="select(kind)">{{ kind === 'solid' ? tr('纯色') : tr('图片') }}</button>
      </div>
      <button v-else class="toggle" role="switch" :aria-label="tr('添加') + title" :aria-checked="selection === 'image'" :disabled="disabled" @click="select(selection === 'none' ? 'image' : 'none')"></button>
    </div>
    <div v-if="selection === 'solid'" class="swatches">
      <button v-for="hex in colors" :key="hex" :style="{backgroundColor: hex}" :aria-label="tr('背景色 ') + hex" :title="hex" :aria-pressed="hex === solid.toUpperCase()" :disabled="disabled" @click="emit('update:modelValue', { kind: 'solid', color: hex })"></button>
    </div>
    <div v-if="selection === 'solid'" class="color-row">
      <input :id="`${fieldId}-picker`" type="color" :value="/^#[\dA-Fa-f]{6}$/.test(solid) ? solid : '#FFFFFF'" :aria-label="title + t('颜色选择', ' color')" :disabled="disabled" @input="color" />
      <label class="sr-only" :for="`${fieldId}-color`">{{ tr('背景十六进制颜色') }}</label><input :id="`${fieldId}-color`" :value="solid" maxlength="7" :disabled="disabled" @input="color" />
    </div>
    <template v-if="selection === 'image'">
      <div v-if="asset" class="asset-summary"><MediaPreview :media-id="asset.thumbnail_media_id" :name="asset.original_name" compact /><div class="min-zero"><span class="path">{{ asset.original_name }}</span><small>{{ asset.width }} × {{ asset.height }}<template v-if="role !== 'background' && !asset.has_alpha"> {{ tr('· 素材自带底色') }}</template></small></div></div>
      <p v-else-if="assetId" class="path muted">{{ tr('素材') }} {{ assetId }}</p>
      <label class="upload-asset" :class="{disabled}">{{ assetId ? tr('更换图片') : t('点击选择或拖入' + title + '图片', 'Choose or drop a ' + title.toLowerCase() + ' image') }}
        <input type="file" class="sr-only" :aria-label="title + t('图片', ' image')" :accept="accept" :disabled="disabled || command.locked.value" @change="choose" />
      </label>
      <small v-if="command.busy.value">{{ tr('正在接收素材并校验…') }}</small>
      <small v-if="!assetId && !command.busy.value" class="muted">{{ tr('文件只传至本机服务，不上传云端。') }}</small>
    </template>
    <ErrorNotice :error="command.error.value" :retry="command.retryable.value" :busy="command.busy.value" @retry="command.retry" />
  </div>
</template>

<style scoped>
.asset-field { min-width: 0; padding: 12px 0; border-top: 1px solid #e9edf4; }
.asset-field.dragging, .upload-asset:focus-within { outline: 2px dashed var(--blue); }
.toggle { min-height: 22px; width: 38px; border-radius: 20px; border: none; padding: 3px; background: #aab6c7; justify-content: flex-start; }
.toggle::before { content: ''; width: 16px; height: 16px; border-radius: 50%; background: white; box-shadow: 0 1px 3px #14214533; }
.toggle[aria-checked=true] { background: var(--blue); }
.toggle[aria-checked=true]::before { transform: translateX(16px); }
.toggle::before { transition: transform .2s cubic-bezier(.22,.75,.25,1), box-shadow .15s; box-shadow: 0 1px 3px #15284530; }
.toggle:hover:not(:disabled) { filter: brightness(.94); background-color: #8596b1; }
.toggle[aria-checked=true]:hover { background: var(--blue); }
.swatches { display: flex; justify-content: space-between; margin: 12px 2px; gap: 5px; }
.swatches button { padding: 0; width: 27px; min-height: 27px; border-radius: 50%; border: 1px solid #14274824; }
.swatches button[aria-pressed=true] { outline: 2px solid var(--blue); outline-offset: 2px; }
.upload-asset { position: relative; overflow: hidden; cursor: pointer; border: 1px dashed #a0b2d5; border-radius: 7px; background: #f5f8ff; color: var(--blue); text-align: center; font-size: 13px; padding: 12px 5px; margin: 10px 0 0; }
.upload-asset.disabled { cursor: default; opacity: .6; }
.upload-asset input[type=file] { inset: 0; width: 1px; height: 1px; min-height: 1px; padding: 0; }
</style>
