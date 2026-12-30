<template>
  <el-tag
    class="status-badge"
    :type="tagType"
    disable-transitions
    effect="light"
    round
    size="small"
  >
    {{ label }}
  </el-tag>
</template>

<script setup lang="ts">
import { computed } from 'vue';

import { translateStatus } from '../utils';

const props = defineProps<{
  status: string | null | undefined;
}>();

const label = computed(() => translateStatus(props.status));
const tagType = computed<'danger' | 'info' | 'success' | 'warning'>(() => {
  switch (props.status) {
    case 'success':
    case 'sent':
      return 'success';
    case 'failed':
    case 'dead':
      return 'danger';
    case 'partial_failed':
    case 'pending':
    case 'retry_wait':
    case 'running':
    case 'sending':
      return 'warning';
    default:
      return 'info';
  }
});
</script>
