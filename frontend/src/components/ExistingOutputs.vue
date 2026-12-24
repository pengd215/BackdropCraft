<script setup lang="ts">
import { ref } from 'vue'
import { t } from '../i18n'

defineProps<{ existing: number; protectedCount: number; total: number; outputs: string[]; disabled: boolean }>()
const emit = defineEmits<{ choose: [action: 'skip' | 'replace'] }>()
const dialog = ref<HTMLDialogElement>()
const confirming = ref(false)
function show() {
  if (!dialog.value?.isConnected || dialog.value.open) return
  confirming.value = false
  dialog.value.showModal()
}
function choose(action: 'skip' | 'replace') {
  dialog.value?.close()
  emit('choose', action)
}
defineExpose({ show })
</script>
<template>
  <dialog ref="dialog" aria-labelledby="existing-title">
    <h2 id="existing-title">
      {{ confirming ? t('确认覆盖已有成图？', 'Replace existing outputs?') : t('发现已有文件', 'Existing files found') }}
    </h2>
    <p v-if="confirming">{{ t('本次将重新生成并替换已核验的成图，原图保持不变。', 'Verified outputs will be regenerated and replaced. Originals will stay unchanged.') }}</p>
    <p v-else-if="existing">{{ t('请选择如何处理本批已有成图。此选择仅应用于本次检查中已核验的文件。', 'Choose what to do with the verified outputs in this batch. This choice only applies to this check.') }}</p>
    <dl>
      <div><dt>{{ t('本批图片', 'Images in batch') }}</dt><dd>{{ total }}</dd></div>
      <div><dt>{{ t('可覆盖的成图', 'Verified outputs') }}</dt><dd>{{ existing }}</dd></div>
      <div v-if="protectedCount"><dt>{{ t('受保护，始终跳过', 'Protected, always skipped') }}</dt><dd>{{ protectedCount }}</dd></div>
    </dl>
    <p v-if="protectedCount" class="protected">{{ t('部分目标文件无法确认归属或内容已改变，程序会保留这些文件。', 'Files with unknown ownership or changed content will be kept.') }}</p>
    <details v-if="outputs.length" :open="confirming">
      <summary>{{ t('查看可覆盖的成图路径', 'Review replaceable outputs') }}</summary>
      <div class="paths"><div v-for="output in outputs" :key="output" class="path">{{ output }}</div></div>
    </details>
    <div class="actions">
      <button @click="dialog?.close()">{{ t('取消', 'Cancel') }}</button>
      <button v-if="confirming" class="replace" :disabled="disabled" @click="choose('replace')">{{ t('确认覆盖', 'Confirm replacement') }} · {{ existing }}</button>
      <template v-else>
        <button v-if="existing" class="replace" :disabled="disabled" @click="confirming = true">{{ t('覆盖成图', 'Replace outputs') }}</button>
        <button class="primary" :disabled="disabled" @click="choose('skip')">{{ t('跳过已有', 'Skip existing') }}</button>
      </template>
    </div>
  </dialog>
</template>
<style scoped>
dialog { width: min(94vw, 468px); padding: 24px; margin: auto; color: var(--ink); border: none; border-radius: 16px; }
dialog::backdrop { background: #14213d70; backdrop-filter: blur(3px); }
dialog p, dl { margin: 12px 0; }
dl { padding: 12px 16px; border-radius: 10px; background: #f3f6fc; }
dl div { display: flex; align-items: center; justify-content: space-between; padding: 3px 0; }
dd { font-weight: 600; }
.paths { max-height: 23vh; overflow: auto; margin: 8px 0; font-size: 13px; }
.protected { color: var(--warning); }
.actions { margin-top: 18px; justify-content: flex-end; }
.replace { color: var(--danger); border-color: #ecc0bd; }
</style>
