<script setup lang="ts">
import { computed, useId, watch } from 'vue'
import { capabilities, useCommand } from '../api'
import { assets } from '../assetStore'
import type { Asset, AssetRef, Background, Role } from '../types'
import ErrorNotice from './ErrorNotice.vue'
import MediaPreview from './MediaPreview.vue'
const props = defineProps<{ role: Role; modelValue: Background | AssetRef | null; disabled?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: Background | AssetRef | null]; busy: [value: boolean] }>()
const fieldId = useId()
const title = computed(() => ({ background: '背景', logo: 'Logo', watermark: '水印' })[props.role])
const selection = computed(() => props.role === 'background' ? (props.modelValue as Background)?.kind || 'solid' : props.modelValue ? 'image' : 'none')
const assetId = computed(() => props.modelValue && 'asset_id' in props.modelValue ? props.modelValue.asset_id : '')
const asset = computed(() => assets[assetId.value])
const solid = computed(() => props.modelValue && 'color' in props.modelValue ? props.modelValue.color : '#FFFFFF')
const accept = computed(() => capabilities.value?.input_formats.map(format => format === 'jpeg' ? '.jpg,.jpeg' : `.${format}`).join(',') || '.png,.jpg,.jpeg,.bmp,.webp')
const command = useCommand()
watch(command.locked, value => emit('busy', value), { flush: 'sync' })
function select(event: Event) {
  const value = (event.target as HTMLSelectElement).value
  emit('update:modelValue', value === 'none' ? null : value === 'solid' ? { kind: 'solid', color: '#FFFFFF' } : props.role === 'background' ? { kind: 'image', asset_id: '' } : { asset_id: '' })
}
function color(event: Event) { emit('update:modelValue', { kind: 'solid', color: (event.target as HTMLInputElement).value }) }
async function upload(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  input.value = ''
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
  <div class="asset-field">
    <label :for="`${fieldId}-kind`">{{ title }}</label>
    <select :id="`${fieldId}-kind`" :value="selection" :disabled="disabled || command.locked.value" @change="select">
      <template v-if="role === 'background'"><option value="solid">纯色背景</option><option value="image">图片背景</option></template>
      <template v-else><option value="none">不添加</option><option value="image">添加图片素材</option></template>
    </select>
    <div v-if="selection === 'solid'" class="color-row">
      <input :id="`${fieldId}-picker`" type="color" :value="/^#[\dA-Fa-f]{6}$/.test(solid) ? solid : '#FFFFFF'" :aria-label="`${title}颜色选择`" :disabled="disabled" @input="color" />
      <label class="sr-only" :for="`${fieldId}-color`">背景十六进制颜色</label><input :id="`${fieldId}-color`" :value="solid" maxlength="7" :disabled="disabled" @input="color" />
    </div>
    <template v-if="selection === 'image'">
      <div v-if="asset" class="asset-summary"><MediaPreview :media-id="asset.thumbnail_media_id" :name="asset.original_name" compact /><div class="min-zero"><span class="path">{{ asset.original_name }}</span><small>{{ asset.width }} × {{ asset.height }}<template v-if="role !== 'background' && !asset.has_alpha"> · 素材自带底色</template></small></div></div>
      <p v-else-if="assetId" class="path muted">素材 {{ assetId }}</p>
      <label :for="`${fieldId}-file`" class="small-label">{{ assetId ? '更换素材' : '选择本地素材' }}</label>
      <input :id="`${fieldId}-file`" type="file" :accept="accept" :disabled="disabled || command.locked.value" @change="upload" />
      <small v-if="command.busy.value">正在接收素材并校验…</small>
      <small v-if="!assetId && !command.busy.value" class="muted">文件只传至本机服务，不上传云端。</small>
    </template>
    <ErrorNotice :error="command.error.value" :retry="command.retryable.value" :busy="command.busy.value" @retry="command.retry" />
  </div>
</template>
