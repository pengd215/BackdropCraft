<script setup lang="ts">
import { computed, ref } from 'vue'
import { t } from '../i18n'
import { pickProducts, type Product } from '../products'

const props = defineProps<{ products: Product[]; disabled: boolean; selected: string[]; perDirectory: boolean; current: string }>()
const emit = defineEmits<{ select: [paths: string[]]; configure: [path: string] }>()
const selectedPaths = computed(() => new Set(props.selected))
const open = ref(new Set<string>())
const total = computed(() => props.products.reduce((n, item) => n + item.files.length, 0))
const existing = computed(() => props.products.reduce((n, item) => n + item.verified, 0))
const protectedCount = computed(() => props.products.reduce((n, item) => n + item.protected, 0))
const reversed = computed(() => pickProducts(props.products, props.selected, true))
function toggle(path: string) {
  const next = new Set(props.selected)
  if (next.has(path)) next.delete(path)
  else next.add(path)
  emit('select', props.products.filter(item => next.has(item.path)).map(item => item.path))
}
const folder = (path: string) => path === '.' ? t('根目录散图', 'Top-level images') : path
</script>
<template>
  <div v-if="!products.length" class="empty-inline">{{ t('没有可处理的原图，请选择其他目录。', 'No source images found. Choose a different folder.') }}</div>
  <template v-else>
    <div class="metrics">
      <div><small>{{ t('产品分组', 'Groups') }}</small><strong>{{ products.length }}</strong></div>
      <div><small>{{ t('原图', 'Originals') }}</small><strong>{{ total }}</strong></div>
      <div><small>{{ t('已有成图', 'Existing') }}</small><strong>{{ existing }}</strong></div>
      <div><small>{{ t('受保护', 'Protected') }}</small><strong>{{ protectedCount }}</strong></div>
    </div>
    <div class="selection">
      <label class="check">
        <input type="checkbox" :checked="!reversed.length" :indeterminate="selected.length > 0 && !!reversed.length" :disabled="disabled"
          @change="emit('select', reversed.length ? products.map(p => p.path) : [])" />
        {{ t('全选', 'Select all') }} · {{ selected.length }} / {{ products.length }}
      </label>
      <button class="quiet" :disabled="disabled" @click="emit('select', reversed)">{{ t('反选', 'Invert') }}</button>
      <small class="muted">{{ t('按文件夹名称自然排序，展开查看原图和成图路径。', 'Natural folder order. Expand for file paths.') }}</small>
    </div>
    <div class="product-list">
      <div v-for="product in products" :key="product.path" class="product" :class="{ current: perDirectory && current === product.path }">
        <div class="product-row">
          <input type="checkbox" :aria-label="t('选择 ', 'Select ') + folder(product.path)" :checked="selectedPaths.has(product.path)" :disabled="disabled" @change="toggle(product.path)" />
          <button class="product-name" :aria-expanded="open.has(product.path)" @click="open.has(product.path) ? open.delete(product.path) : open.add(product.path)">
            <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m6 3 5 5-5 5"/></svg>
            <span v-if="product.number != null" class="serial">{{ String(product.number).padStart(3, '0') }}</span>
            <span class="min-zero path"><strong>{{ folder(product.path) }}</strong>
              <small>{{ product.files[0]?.output_relative_path?.split('/').pop() }}</small>
            </span>
          </button>
          <div class="totals">
            <span>{{ product.files.length }} {{ t('张', 'images') }}</span>
            <small v-if="product.verified">{{ t('已有', 'Existing') }} {{ product.verified }}</small>
            <small v-if="product.protected" class="protected">{{ t('受保护', 'Protected') }} {{ product.protected }}</small>
          </div>
          <button v-if="perDirectory" class="quiet" :disabled="disabled" @click="emit('configure', product.path)">{{ t('配置', 'Edit') }}</button>
        </div>
        <div v-if="open.has(product.path)" class="product-files">
          <div v-for="file in product.files" :key="file.scan_item_id" class="path">
            <span>{{ file.relative_path }}</span>
            <small>→ {{ file.output_relative_path }}
              <b v-if="file.existing === 'protected'" class="protected">{{ t('受保护', 'Protected') }}</b>
              <b v-else-if="file.existing === 'verified'">{{ t('已有成图', 'Existing output') }}</b>
            </small>
          </div>
        </div>
      </div>
    </div>
  </template>
</template>
<style scoped>
.metrics { display: grid; grid-template-columns: repeat(4, minmax(0,1fr)); background: #f6f8fc; border-radius: 10px; padding: 12px 0; }
.metrics div { padding: 0 14px; }
.metrics div + div { border-left: 1px solid var(--line); }
.metrics strong { display: block; font-size: 21px; font-variant-numeric: tabular-nums; }
small { color: var(--muted); display: block; }
.selection { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 10px 0; }
.selection label { margin: 0; }
.selection small { margin-left: auto; }
.selection button, .product-row .quiet { font-size: 12px; min-height: 28px; padding: 3px 6px; }
.product-list { max-height: 48vh; overflow: auto; }
.product { border-top: 1px solid #e8edf4; padding: 5px; }
.product.current { background: #f4f7ff; }
.product-row { display: flex; gap: 10px; align-items: center; font-size: 13px; }
.product-row input { margin: 0; }
.product-name { padding: 4px; text-align: left; display: flex; flex: 1; min-width: 0; gap: 10px; justify-content: start; border-color: transparent; background: transparent; }
.product-name svg { width: 14px; height: 14px; flex-shrink: 0; fill: none; stroke: var(--muted); stroke-width: 1.6; transition: transform .15s; }
.product-name[aria-expanded=true] svg { transform: rotate(90deg); }
.serial { color: var(--blue); font-variant-numeric: tabular-nums; background: #edf2ff; border-radius: 5px; padding: 2px 6px; }
.totals { text-align: right; }
.product-files { font-size: 13px; margin: 4px 0 6px 30px; background: #f6f8fc; border-radius: 7px; padding: 4px 12px; }
.product-files div { padding: 6px 0; }
.product-files div + div { border-top: 1px solid var(--line); }
.protected { color: var(--warning); }
@media (max-width: 600px) {
  .metrics div { padding-inline: 6px; }
  .metrics { grid-template-columns: repeat(2, minmax(0,1fr)); gap: 6px; }
  .selection small { margin: 0; }
  .product-row, .product-name { gap: 4px; }
  .serial { padding: 2px; }
}
</style>
