<script setup lang="ts">
import type { ApiErrorBody } from '../types'
defineProps<{ error?: ApiErrorBody | null; retry?: boolean; busy?: boolean }>()
defineEmits<{ retry: [] }>()
</script>
<template>
  <div v-if="error" class="notice danger" role="alert">
    <strong>{{ error.message }}</strong>
    <ul v-if="error.details?.length" class="error-details"><li v-for="(detail, index) in error.details" :key="index">{{ detail.relative_path || detail.field }} {{ detail.reason }}</li></ul>
    <small>{{ error.code }}<template v-if="error.request_id"> · 请求 {{ error.request_id }}</template></small>
    <button v-if="retry" type="button" :disabled="busy" @click="$emit('retry')">{{ busy ? '正在重发…' : '重试原请求' }}</button>
  </div>
</template>
