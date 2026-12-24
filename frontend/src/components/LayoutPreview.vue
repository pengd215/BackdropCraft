<script setup lang="ts">
import { tr } from '../i18n'
import { computed } from 'vue'
import { capabilities, mediaUrl } from '../api'
import { assets } from '../assetStore'
import type { Materials, Upload } from '../types'

const props = defineProps<{ materials: Materials; ratio: string; source: Upload | null }>()
const layout = computed(() => capabilities.value?.layout_profile)
const aspect = computed(() => props.ratio === '4:3' ? 4 / 3 : props.source ? props.source.width / props.source.height : 1)
function thumbnail(role: keyof Materials) {
  const ref = props.materials[role]
  if (!ref || !('asset_id' in ref)) return
  const media = assets[ref.asset_id]?.thumbnail_media_id
  return media ? mediaUrl(media) : undefined
}
function position(role: 'logo' | 'watermark') {
  if (!layout.value) return {}
  const spec = layout.value[role]
  const margin = layout.value.margin_fraction_of_short_side
  const vertical = margin * Math.min(1, aspect.value)
  const horizontal = margin / Math.max(1, aspect.value)
  return {
    right: horizontal * 100 + '%', [spec.anchor === 'top_right' ? 'top' : 'bottom']: vertical * 100 + '%',
    width: spec.width_fraction * 100 + '%', maxHeight: (1 - 2 * vertical) * 100 + '%',
    objectPosition: spec.anchor === 'top_right' ? 'right top' : 'right bottom', opacity: spec.opacity,
  }
}
</script>
<template>
  <div class="layout-stage">
    <div class="layout-sheet" :style="{ aspectRatio: aspect, width: 'min(88%, ' + (aspect * 85) + 'cqh)', backgroundColor: materials.background.kind === 'solid' ? materials.background.color : undefined }">
      <img v-if="thumbnail('background')" class="layout-bg" :src="thumbnail('background')" :alt="tr('背景图')" />
      <span>{{ tr('商品位置') }}</span>
      <template v-for="role in (['logo', 'watermark'] as const)" :key="role">
        <img v-if="thumbnail(role)" :style="position(role)" :src="thumbnail(role)" :alt="role === 'logo' ? 'Logo' : tr('水印')" />
      </template>
    </div>
  </div>
  <small class="muted">{{ tr('仅示意全局素材的位置和透明度。') }}{{ !source && ratio === 'original' ? tr('这里以方图为例。') : '' }}{{ tr('实际抠图请在处理后查看。') }}</small>
</template>
<style scoped>
.layout-stage { container-type: size; height: clamp(260px, 40vh, 480px); display: grid; place-items: center; background: #eef1f6; border-radius: 10px; margin-bottom: 8px; }
.layout-sheet { overflow: hidden; position: relative; background: #fff; display: grid; place-items: center; box-shadow: 0 3px 16px #1729451a; }
.layout-sheet span { position: absolute; background: #eef2f9ca; color: #4a6087; text-align: center; border: 1px dashed #a7b7d3; padding: 10% 6%; font-size: 12px; }
img { position: absolute; object-fit: contain; }
.layout-bg { inset: 0; width: 100%; height: 100%; object-fit: cover; }
</style>
