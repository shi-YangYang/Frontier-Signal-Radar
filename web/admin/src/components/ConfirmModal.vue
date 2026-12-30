<template>
  <el-dialog
    :model-value="open"
    :title="title"
    align-center
    append-to-body
    class="confirm-modal"
    width="min(520px, calc(100vw - 32px))"
    @update:model-value="handleVisibleChange"
  >
    <div class="confirm-modal-body">
      <p>{{ body }}</p>
      <p v-if="detail" class="muted confirm-modal-detail">{{ detail }}</p>
    </div>
    <template #footer>
      <el-button @click="emit('cancel')">{{ t('actions.cancel') }}</el-button>
      <el-button type="danger" @click="emit('confirm')">{{ t('actions.confirmDelete') }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { t } from '../i18n';

defineProps<{
  body: string;
  detail?: string;
  open: boolean;
  title: string;
}>();

const emit = defineEmits<{
  cancel: [];
  confirm: [];
}>();

function handleVisibleChange(visible: boolean): void {
  if (!visible) {
    emit('cancel');
  }
}
</script>
