<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { t } from '../i18n'
import { closeOnboarding, onboardingOpen } from '../onboarding'

const dialog = ref<HTMLDialogElement>()
const index = ref(0)

const slides = computed(() => [
  {
    key: 'start',
    title: t('先选一种处理方式', 'Choose how to process'),
    body: t('整批商品图用「文件夹批量」，临时改一张用「单图处理」。', 'Use Batch folder for a full set of products, or Single image for a quick one-off.'),
    points: [
      t('单图默认保存到桌面，可勾选「选图后自动处理」', 'Single images save to the Desktop by default; optionally enable “Process automatically after selecting”'),
      t('批量按文件夹里的产品分组处理，原图只读不改名', 'Batch mode groups products by folder and never renames originals'),
    ],
    tip: t('不确定从哪开始？先用「单图处理」拖入一张商品图试试。', 'Not sure where to start? Drag one product image into Single image.'),
  },
  {
    key: 'batch',
    title: t('批量按产品文件夹分组', 'How batch mode groups products'),
    body: t('「文件夹批量」会把每个一级子文件夹当作一个产品，原图不改名、不移动。', 'Batch mode treats each top-level folder as one product; originals stay untouched.'),
    points: [
      t('按起始编号自动编号，成品写入各产品的「产品成图」', 'Auto-number from the start ID and save outputs into each product’s 产品成图 folder'),
      t('补拍会沿用已分配编号；取消勾选可改用独立输出目录', 'Reshoots keep assigned numbers; uncheck to use a separate output folder'),
      t('已有成图先确认跳过或覆盖，手工修改过的文件受保护', 'Existing outputs ask before skip or replace; hand-edited files stay protected'),
    ],
    tip: t('需要不同目录用不同素材？在「素材配置」切到「按子目录配置」，未单独设置的目录继承统一素材。', 'Need different assets per folder? Switch Material settings to per-folder rules; unset folders inherit the shared setup.'),
  },
  {
    key: 'paths',
    title: t('文件夹路径不用手打', 'Folder paths without typing'),
    body: t('点「选择原图文件夹」直接选目录，或把路径粘贴到输入框。', 'Use “Choose source folder”, or paste a path into the field.'),
    points: [
      t('在资源管理器地址栏按 Ctrl+L 可复制当前文件夹路径', 'Press Ctrl+L in File Explorer’s address bar to copy the current folder path'),
      t('也可以 Shift+右键文件夹 →「复制为路径」再粘贴', 'Or Shift+right-click a folder → “Copy as path”, then paste'),
      t('输出目录与输入目录不能互相嵌套；任务详情里可一键「复制保存路径」', 'Keep output and input folders separate; task details can copy a saved output path'),
    ],
    tip: t('单图处理支持直接拖入图片，不需要填路径。', 'Single images can be dragged in directly — no path needed.'),
  },
  {
    key: 'presets',
    title: t('常用方案，一次配置反复用', 'Save a preset, reuse it anytime'),
    body: t('配好背景、Logo、水印和画布比例后，点右上角「常用方案」保存当前组合，下次一键套用。', 'Once background, logo, watermark and ratio are set, save them as a preset from the top-right “Common presets” button.'),
    points: [
      t('方案保存素材与画布比例，不保存亮度调节值', 'Presets store assets and canvas ratio, not the brightness value'),
      t('同一批不同目录的素材可在「按子目录配置」中单独设置', 'Per-folder material rules cover different folders in one batch'),
      t('处理前点「查看排版示意」，先确认 Logo、水印和商品位置', 'Use “Preview layout” first to check logo, watermark and product placement'),
    ],
    tip: t('把最常用的主图风格存成方案，可少配很多次。', 'Save your most-used product style to avoid repetitive setup.'),
  },
  {
    key: 'brightness',
    title: t('亮度：先预览，再批量产出', 'Brightness: preview first, then batch'),
    body: t('打开「亮度调节」开关后，检查通过不会立刻出图，而是先生成第一张可处理商品图的预览。', 'With Brightness tuning on, checking the plan renders a preview from the first processable product instead of writing outputs immediately.'),
    points: [
      t('拖动 50%–200% 查看提亮/压暗效果并确认', 'Drag 50%–200% to preview and confirm'),
      t('确认后整批按同一亮度处理；关闭开关保持 100% 原亮度', 'The whole batch uses that brightness; switch off keeps 100%'),
      t('计划就绪后还能点「调节亮度」再次打开预览', 'Use “Adjust brightness” on a ready plan to reopen the preview'),
    ],
    tip: t('亮度只作用于抠图后的商品，不会改变背景和素材亮度。', 'Brightness only affects the cut-out product, not backgrounds or assets.'),
  },
  {
    key: 'models',
    title: t('本机模型与外部模型', 'Local and external models'),
    body: t('顶部「模型设置」可选择本机模型或外部 API 模型。', 'Open Model settings at the top to choose local models or external API models.'),
    points: [
      t('本机模型：高清、增强（BiRefNet，边缘更细但 CPU 较慢）、快速', 'Local: HD, Enhanced (BiRefNet, finer edges but slower on CPU), and Fast'),
      t('外部模型：腾讯云、火山引擎、fal.ai、Photoroom，填自己的凭据并测试连接后启用', 'External: Tencent Cloud, Volcengine, fal.ai and Photoroom — enter your own credentials, test, then enable'),
      t('默认在本机处理；只有启用外部模型时图片才会发给厂商，凭据用 Windows DPAPI 加密保存', 'Local by default; only external models send images to providers. Credentials are encrypted with Windows DPAPI'),
    ],
    tip: t('成品和历史任务都在本机；随时可从侧栏「新手引导」再次查看。', 'Outputs and history stay local; reopen this guide anytime from “Getting started” in the sidebar.'),
  },
])

const slide = computed(() => slides.value[index.value]!)
const total = computed(() => slides.value.length)

function show() {
  if (dialog.value && !dialog.value.open) {
    index.value = 0
    dialog.value.showModal()
  }
}
function close() {
  dialog.value?.close()
  closeOnboarding()
}
function next() {
  if (index.value >= total.value - 1) {
    close()
    return
  }
  index.value++
}
function prev() {
  if (index.value > 0) index.value--
}
function go(value: number) {
  index.value = Math.max(0, Math.min(total.value - 1, value))
}

watch(onboardingOpen, open => {
  if (open) show()
  else if (dialog.value?.open) dialog.value.close()
}, { flush: 'post' })
onMounted(() => { if (onboardingOpen.value) show() })
</script>

<template>
  <dialog ref="dialog" class="guide-dialog" aria-labelledby="guide-title" @cancel.prevent="close" @keydown.left.prevent="prev" @keydown.right.prevent="next">
    <article class="guide-card">
      <header class="guide-head">
        <span class="guide-kicker">{{ t('快速上手', 'Quick start') }} · {{ index + 1 }} / {{ total }}</span>
        <button type="button" class="quiet dismiss" :aria-label="t('关闭新手引导', 'Close guide')" @click="close">×</button>
      </header>

      <div class="guide-visual" aria-hidden="true">
        <template v-if="slide.key === 'start'">
          <div class="viz-source">
            <div class="viz-tabs"><span class="active">文件夹批量</span><span>单图处理</span></div>
            <div class="viz-lines"><i class="wide"></i><i></i><i class="short"></i></div>
            <div class="viz-drop">＋ 拖入一张商品图</div>
          </div>
        </template>
        <template v-else-if="slide.key === 'batch'">
          <div class="viz-tree">
            <div class="viz-folder root">商品原图</div>
            <div class="viz-branches">
              <div class="viz-folder">产品 A <small>→ 产品成图/001-01.png</small></div>
              <div class="viz-folder">产品 B <small>→ 产品成图/002-01.png</small></div>
            </div>
          </div>
        </template>
        <template v-else-if="slide.key === 'paths'">
          <div class="viz-path">
            <div class="viz-address"><span class="viz-key">Ctrl+L</span> E:\商品\春季新品</div>
            <div class="viz-arrow">↓ 粘贴</div>
            <div class="viz-input">E:\商品\春季新品<span class="viz-caret"></span></div>
          </div>
        </template>
        <template v-else-if="slide.key === 'presets'">
          <div class="viz-preset">
            <div class="viz-card"><strong>常用方案</strong><span>白底主图</span></div>
            <div class="viz-layers"><span>背景 #FFFFFF</span><span>Logo · 左上</span><span>水印 · 居中</span><span>比例 1:1</span></div>
          </div>
        </template>
        <template v-else-if="slide.key === 'brightness'">
          <div class="viz-bright">
            <div class="viz-preview"><span>100%</span><span class="bright">135%</span></div>
            <div class="viz-slider"><i></i><b></b></div>
          </div>
        </template>
        <template v-else>
          <div class="viz-models">
            <div class="viz-tabs"><span class="active">本机模型</span><span>外部模型</span></div>
            <div class="viz-chips">
              <span>高清</span><span>增强 BiRefNet</span><span>快速</span>
              <span class="ext">腾讯云</span><span class="ext">火山引擎</span><span class="ext">fal.ai</span><span class="ext">Photoroom</span>
            </div>
          </div>
        </template>
      </div>

      <h2 id="guide-title">{{ slide.title }}</h2>
      <p class="guide-body">{{ slide.body }}</p>
      <ul class="guide-points">
        <li v-for="point in slide.points" :key="point">{{ point }}</li>
      </ul>
      <p class="guide-tip"><strong>{{ t('小提示：', 'Tip: ') }}</strong>{{ slide.tip }}</p>

      <footer class="guide-foot">
        <div class="guide-dots" role="group" :aria-label="t('引导步骤', 'Guide steps')">
          <button v-for="(item, i) in slides" :key="item.key" type="button" :class="{ active: i === index }" :aria-label="t('第 ', 'Step ') + (i + 1) + t(' 页', '')" :aria-current="i === index ? 'step' : undefined" @click="go(i)"></button>
        </div>
        <div class="guide-actions">
          <button type="button" class="quiet" @click="close">{{ t('跳过', 'Skip') }}</button>
          <button v-if="index > 0" type="button" @click="prev">{{ t('上一步', 'Back') }}</button>
          <button type="button" class="primary" @click="next">{{ index === total - 1 ? t('开始使用', 'Get started') : t('下一步', 'Next') }}</button>
        </div>
      </footer>
    </article>
  </dialog>
</template>

<style scoped>
.guide-dialog { width: min(660px, 94vw); max-height: 92dvh; overflow: auto; padding: 0; margin: auto; border: none; border-radius: 18px; color: var(--ink); box-shadow: 0 24px 80px #10235233; }
.guide-dialog::backdrop { background: #101f3970; backdrop-filter: blur(3px); }
.guide-card { padding: 20px 26px 22px; display: grid; gap: 12px; }
.guide-head { display: flex; align-items: center; justify-content: space-between; }
.guide-kicker { font-size: 12px; font-weight: 600; color: var(--blue); letter-spacing: .02em; }
.dismiss { font-size: 24px; color: var(--muted); padding: 0; width: 32px; }
.guide-visual { height: 168px; border-radius: 14px; background: linear-gradient(135deg, #eef3ff 0%, #f6f9ff 60%, #eef8f5 100%); border: 1px solid #dbe6fb; display: grid; place-items: center; padding: 16px; overflow: hidden; }
.guide-visual > div { width: min(420px, 100%); }
.viz-tabs { display: inline-flex; gap: 4px; padding: 3px; background: #e5eaf3; border-radius: 8px; font-size: 12px; color: var(--muted); }
.viz-tabs span { padding: 4px 12px; border-radius: 6px; }
.viz-tabs .active { background: #fff; color: var(--blue); font-weight: 600; box-shadow: 0 1px 4px #21396522; }
.viz-source { display: grid; gap: 10px; justify-items: start; }
.viz-lines { width: 100%; display: grid; gap: 6px; }
.viz-lines i { display: block; height: 8px; border-radius: 4px; background: #d5e0f2; width: 78%; }
.viz-lines i.wide { width: 100%; background: #c5d4ee; }
.viz-lines i.short { width: 46%; }
.viz-drop { width: 100%; border: 1px dashed #9fb4dc; border-radius: 10px; padding: 10px 12px; text-align: center; font-size: 12px; color: #47628f; background: #ffffffb8; }
.viz-tree { display: grid; gap: 8px; justify-items: center; }
.viz-folder { background: #fff; border: 1px solid #cfdcf3; border-radius: 9px; padding: 7px 13px; font-size: 12px; font-weight: 600; color: #2e4a7a; box-shadow: 0 2px 6px #21396512; white-space: nowrap; }
.viz-folder small { font-weight: 400; color: var(--muted); margin-left: 6px; }
.viz-folder.root { background: #e8f0ff; border-color: #b4c8f0; }
.viz-branches { display: flex; gap: 10px; flex-wrap: wrap; justify-content: center; }
.viz-path { display: grid; gap: 8px; justify-items: center; font-size: 12px; }
.viz-address, .viz-input { width: 100%; background: #fff; border: 1px solid #cfdcf3; border-radius: 8px; padding: 8px 11px; color: #2e4a7a; display: flex; align-items: center; gap: 7px; }
.viz-address { color: #48618a; }
.viz-key { background: #2e4a7a; color: #fff; border-radius: 5px; padding: 1px 6px; font-size: 11px; font-weight: 600; }
.viz-arrow { color: #6b81a5; }
.viz-input { border-color: var(--blue); box-shadow: 0 0 0 2px #3f6fe522; }
.viz-caret { width: 2px; height: 14px; background: var(--blue); animation: blink 1.2s step-end infinite; }
.viz-preset { display: grid; grid-template-columns: 130px 1fr; gap: 12px; align-items: center; }
.viz-card { background: #fff; border: 1px solid #cfdcf3; border-radius: 10px; padding: 10px 12px; display: grid; gap: 3px; font-size: 12px; box-shadow: 0 2px 6px #21396512; }
.viz-card span { color: var(--blue); font-weight: 600; }
.viz-layers { display: flex; flex-wrap: wrap; gap: 6px; }
.viz-layers span { background: #fff; border: 1px solid #d5e0f2; border-radius: 999px; padding: 4px 9px; font-size: 11px; color: #48618a; }
.viz-bright { display: grid; gap: 12px; }
.viz-preview { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.viz-preview span { height: 66px; border-radius: 10px; display: grid; place-items: center; font-size: 12px; font-weight: 600; color: #fff; background: #7f93b5; }
.viz-preview span.bright { background: #3e6fe6; }
.viz-slider { position: relative; height: 28px; display: grid; align-items: center; }
.viz-slider::before { content: ''; height: 6px; border-radius: 3px; background: #cfdcf3; }
.viz-slider i { position: absolute; left: 0; width: 58%; height: 6px; border-radius: 3px; background: var(--blue); }
.viz-slider b { position: absolute; left: 58%; width: 18px; height: 18px; border-radius: 50%; background: #fff; border: 3px solid var(--blue); transform: translateX(-50%); }
.viz-models { display: grid; gap: 10px; justify-items: start; }
.viz-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.viz-chips span { background: #fff; border: 1px solid #cfdcf3; border-radius: 8px; padding: 5px 10px; font-size: 12px; color: #2e4a7a; }
.viz-chips span.ext { border-color: #b4d9cd; color: #1f6b55; background: #f2fbf7; }
h2 { margin: 4px 0 0; font-size: 20px; }
.guide-body { margin: 0; font-size: 14px; line-height: 1.6; color: #334766; }
.guide-points { margin: 0; padding-left: 19px; display: grid; gap: 6px; font-size: 13px; line-height: 1.55; color: #3f5575; }
.guide-tip { margin: 2px 0 0; padding: 10px 12px; border-radius: 9px; background: #fff7e8; border: 1px solid #f0d39b; color: #6b4a12; font-size: 12.5px; line-height: 1.55; }
.guide-foot { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 4px; flex-wrap: wrap; }
.guide-dots { display: flex; gap: 6px; align-items: center; }
.guide-dots button { width: 8px; height: 8px; padding: 0; min-height: 0; border-radius: 50%; border: none; background: #cfd9ea; }
.guide-dots button.active { width: 22px; border-radius: 999px; background: var(--blue); }
.guide-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-left: auto; }
@keyframes blink { 50% { opacity: 0; } }
@media (prefers-reduced-motion: reduce) { .viz-caret { animation: none; } }
@media (max-width: 560px) {
  .guide-card { padding: 16px; }
  .guide-visual { height: 148px; padding: 10px; }
  .viz-preset { grid-template-columns: 1fr; }
}
</style>
