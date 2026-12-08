<script setup lang="ts">
import { useId } from 'vue'
import type { AssetRef, Background, OverlayRule, Role, Rule } from '../types'
import AssetField from './AssetField.vue'
const props = defineProps<{ role: Role; modelValue: Rule<Background> | OverlayRule; disabled: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: Rule<Background> | OverlayRule]; busy: [value: boolean] }>()
const fieldId = useId()
function change(event: Event) {
  const mode = (event.target as HTMLSelectElement).value
  if (mode === 'inherit') emit('update:modelValue', { mode })
  else if (mode === 'none' && props.role !== 'background') emit('update:modelValue', { mode })
  else if (props.role === 'background') emit('update:modelValue', { mode: 'set', value: { kind: 'solid', color: '#FFFFFF' } })
  else emit('update:modelValue', { mode: 'set', value: { asset_id: '' } })
}
function setValue(value: Background | AssetRef | null) {
  if (!value) emit('update:modelValue', { mode: 'none' })
  else if ('kind' in value) emit('update:modelValue', { mode: 'set', value })
  else emit('update:modelValue', { mode: 'set', value })
}
</script>
<template>
  <div class="rule-field">
    <label :for="fieldId">{{ role === 'background' ? '背景规则' : role === 'logo' ? 'Logo 规则' : '水印规则' }}</label>
    <select :id="fieldId" :value="modelValue.mode" :disabled="disabled" @change="change"><option value="inherit">继承上级</option><option value="set">指定素材</option><option v-if="role !== 'background'" value="none">不添加</option></select>
    <AssetField v-if="modelValue.mode === 'set'" :role="role" :model-value="modelValue.value" :disabled="disabled" @update:model-value="setValue" @busy="emit('busy', $event)" />
    <small v-else class="muted">{{ modelValue.mode === 'inherit' ? '跟随最近祖先覆盖，没有覆盖则使用全局配置。' : '当前目录及未单独指定的后代均不添加。' }}</small>
  </div>
</template>
