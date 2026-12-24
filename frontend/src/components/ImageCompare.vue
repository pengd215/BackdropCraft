<script setup lang="ts">
import { tr } from '../i18n'
import { computed, ref } from 'vue'
import type { JobItem } from '../types'
import MediaPreview from './MediaPreview.vue'

const props = defineProps<{ item: JobItem }>()
const original = computed(() => props.item.input?.preview_media_id || props.item.input?.thumbnail_media_id)
const result = computed(() => props.item.output?.preview_media_id || props.item.output?.thumbnail_media_id)
const sameSize = computed(() => !!props.item.input?.width && props.item.input.width === props.item.output?.width && props.item.input.height === props.item.output?.height)
const modes = computed(() => [
  { key: 'result', title: '成品' }, { key: 'original', title: '原图' },
  ...(original.value && result.value ? [{ key: 'pair', title: '并排' }] : []),
  ...(sameSize.value && original.value && result.value ? [{ key: 'split', title: '滑动对比' }] : []),
])
const manual = ref('')
const mode = computed(() => modes.value.find(m => m.key === manual.value)?.key ||
  (original.value && result.value ? sameSize.value ? 'split' : 'pair' : result.value ? 'result' : 'original'))
const split = ref(50)
const expanded = ref<HTMLDialogElement>()
const inputSize = computed(() => props.item.input?.width ? props.item.input.width + ' × ' + props.item.input.height : '')
const outputSize = computed(() => props.item.output ? props.item.output.width + ' × ' + props.item.output.height : '')
</script>
<template>
  <div class="compare">
    <div class="preview-toolbar">
      <div class="segmented" :aria-label="tr('图片预览类型')"><button v-for="option in modes" :key="option.key" :class="{selected:mode === option.key}" :aria-pressed="mode === option.key" @click="manual = option.key">{{ tr(option.title) }}</button></div>
      <button v-if="result" class="quiet" @click="expanded?.showModal()">{{ tr('放大成品 ↗') }}</button>
    </div>
    <div class="stage" :class="mode" :style="{ '--divider': split + '%' }">
      <div v-if="mode !== 'original'" class="picture after">
        <MediaPreview :media-id="result" :name="item.relative_path + tr(' 成品')" :empty="tr('成品尚未生成')" />
        <span>{{ tr('成品') }}</span>
      </div>
      <div v-if="mode !== 'result'" class="picture before">
        <MediaPreview :media-id="original" :name="item.relative_path + tr(' 原图预览')" :empty="tr('暂无原图预览，请查看处理状态。')" />
        <span>{{ item.input?.preview_media_id ? tr('原图') : tr('原图缩略图') }}</span>
      </div>
      <template v-if="mode === 'split'">
        <div class="divider"><b>‹ ›</b></div>
        <input v-model.number="split" type="range" :aria-label="tr('原图可见比例')" :aria-valuetext="split + tr('% 原图')" min="0" max="100" />
      </template>
    </div>
    <p class="muted footnote"><span v-if="inputSize">{{ tr('原图') }} {{ inputSize }}</span><span v-if="outputSize">　{{ tr('成品') }} {{ outputSize }}</span>
      <span v-if="mode === 'split'">　{{ tr('拖动分隔线或使用方向键对比') }}</span><span v-else-if="mode === 'pair' && !sameSize">　{{ tr('画布已扩展，按各自比例显示') }}</span>
    </p>
    <dialog ref="expanded" @keydown.esc.stop>
      <div class="split"><strong class="path">{{ item.relative_path }} {{ tr('· 成品预览') }}</strong><button @click="expanded?.close()">{{ tr('关闭') }}</button></div>
      <MediaPreview :media-id="result" :name="item.relative_path + tr(' 成品大图')" />
    </dialog>
  </div>
</template>
<style scoped>
.compare { min-width: 0; }
.stage { position: relative; display: grid; overflow: hidden; border-radius: 10px; background: #eff2f7; }
.picture { position: relative; min-width: 0; grid-area: 1/1; }
.picture span { position: absolute; top: 12px; left: 12px; padding: 3px 10px; border-radius: 6px; color: white; background: #1b273ecc; font-size: 12px; }
.after span { left: auto; right: 12px; }
.stage.split .before { clip-path: inset(0 calc(100% - var(--divider)) 0 0); }
.stage.split { display: grid; grid-template-columns: 100%; }
.stage.split:focus-within { outline: 3px solid var(--blue); outline-offset: 2px; }
.stage input[type=range] { appearance: none; position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; padding: 0; opacity: 0; cursor: ew-resize; touch-action: pan-y; }
.stage input::-webkit-slider-thumb { appearance: none; width: 1px; height: 100%; }
.divider { pointer-events: none; position: absolute; left: var(--divider); top: 0; height: 100%; width: 2px; background: white; box-shadow: 0 0 4px #16274b70; }
.divider b { position: absolute; top: 50%; transform: translate(-50%,-50%); width: 38px; height: 38px; text-align: center; line-height: 36px; font-size: 20px; color: var(--blue); background: white; border-radius: 50%; box-shadow: 0 2px 12px #1b274036; }
.pair { grid-template-columns: 1fr 1fr; gap: 4px; background: white; }
.pair .after { grid-area: 1/2; }
dialog { width: 94vw; margin: auto; border: none; border-radius: 14px; padding: 16px; color: var(--ink); }
dialog::backdrop { background: #14213dcc; }
dialog .split { margin-bottom: 10px; }
dialog :deep(.media-frame) { height: 78dvh; min-height: 200px; }
@media(max-width: 520px) {
  .preview-toolbar .segmented button { padding: 4px 8px; }
  .pair { grid-template-columns: 1fr; }
  .pair .after { grid-area: 2/1; }
  .pair :deep(.media-frame) { height: 240px; min-height: 160px; }
}
</style>
