<script setup lang="ts">
import { tr } from '../i18n'
import { assets } from '../assetStore'
import { computed, useId } from 'vue'
import type { AssetRef, Background, OverlayRule, Role, Rule } from '../types'
import AssetField from './AssetField.vue'
const props = defineProps<{ role: Role; source: string; effective: Background | AssetRef | null; modelValue: Rule<Background> | OverlayRule; disabled: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: Rule<Background> | OverlayRule]; busy: [value: boolean] }>()
const fieldId = useId()
const inherited = computed(() => {
  const value = props.effective
  if (!value) return tr('不添加')
  if ('color' in value) return value.color
  return assets[value.asset_id]?.original_name || tr('待选择图片')
})
function change(mode: 'inherit' | 'set' | 'none') {
  if (props.disabled || mode === props.modelValue.mode) return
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
    <div class="rule-options">
      <strong :id="fieldId">{{ role === 'background' ? tr('背景') : role === 'logo' ? 'Logo' : tr('水印') }}</strong>
      <div class="segmented slide-choice" :class="{ triple: role !== 'background' }" role="group" :aria-labelledby="fieldId">
        <button v-for="(title, mode) in { inherit: tr('跟随上级'), set: tr('单独设置') }" :key="mode" :class="{ selected: modelValue.mode === mode }" :disabled="disabled" :aria-pressed="modelValue.mode === mode" @click="change(mode)">{{ title }}</button>
        <button v-if="role !== 'background'" :class="{ selected: modelValue.mode === 'none' }" :disabled="disabled" :aria-pressed="modelValue.mode === 'none'" @click="change('none')">{{ tr('不添加') }}</button>
      </div>
    </div>
    <AssetField embedded v-if="modelValue.mode === 'set'" :role="role" :model-value="modelValue.value" :disabled="disabled" @update:model-value="setValue" @busy="emit('busy', $event)" />
    <small v-else-if="modelValue.mode === 'inherit'" class="muted path">
      {{ tr('沿用') }}{{ source === '.' ? tr('全局默认') : '「' + source + '」' }} · <span v-if="effective && 'color' in effective" class="inherited-color" :style="{ backgroundColor: effective.color }"></span>{{ inherited }}
    </small>
    <small v-else class="muted">{{ tr('本目录不添加，其他同级目录不受影响。') }}</small>
  </div>
</template>
