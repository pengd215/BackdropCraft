<script setup lang="ts">
import { tr, errorText, reasonText } from '../i18n'
import type { ApiErrorBody } from '../types'
defineProps<{ error?: ApiErrorBody | null; retry?: boolean; busy?: boolean }>()
defineEmits<{ retry: [] }>()
</script>
<template>
  <div v-if="error" class="notice danger" role="alert">
    <strong>{{ errorText(error) }}</strong>
    <ul v-if="error.details?.length" class="error-details"><li v-for="(detail, index) in error.details" :key="index">{{ detail.relative_path || detail.field }} {{ reasonText(detail.reason) }}</li></ul>
    <small>{{ error.code }}<template v-if="error.request_id"> {{ tr('· 请求') }} {{ error.request_id }}</template></small>
    <button v-if="retry" type="button" :disabled="busy" @click="$emit('retry')">{{ busy ? tr('正在重发…') : tr('重试原请求') }}</button>
  </div>
</template>
