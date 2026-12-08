<script setup lang="ts">
import type { ResolvedDirectory, Role } from '../types'
import { materialText } from '../format'
defineProps<{ directories: ResolvedDirectory[] }>()
const roles: Role[] = ['background', 'logo', 'watermark']
</script>
<template>
  <div class="resolved-list">
    <details v-for="directory in directories" :key="directory.relative_path" class="rule-result">
      <summary><span class="path">{{ directory.relative_path === '.' ? '根目录（全局）' : directory.relative_path }}</span><small v-if="directory.direct_item_count !== undefined">直属 {{ directory.direct_item_count }} / 子树 {{ directory.subtree_item_count }}</small></summary>
      <dl v-if="directory.effective" class="facts"><template v-for="role in roles" :key="role"><dt>{{ role === 'background' ? '背景' : role === 'logo' ? 'Logo' : '水印' }}</dt><dd class="path">{{ materialText(directory.effective, role) }}<small>来源：{{ directory.inherited_from?.[role] === 'global' ? '全局配置' : directory.inherited_from?.[role] || '服务未返回' }}</small></dd></template></dl>
      <p v-else class="muted">此目录尚无成功解析的规则，不推断生效素材。</p>
    </details>
  </div>
</template>
