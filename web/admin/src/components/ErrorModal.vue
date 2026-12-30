<template>
  <el-dialog
    :model-value="open"
    :title="t('modal.errorTitle')"
    align-center
    append-to-body
    class="error-modal"
    width="min(760px, calc(100vw - 32px))"
    @update:model-value="handleVisibleChange"
  >
    <div v-if="parsedErrors.length === 1 && parsedErrors[0].account === null" class="raw-error">
      {{ parsedErrors[0].error }}
    </div>
    <div v-else class="table-wrap">
      <table class="compact-table">
        <thead>
          <tr>
            <th>{{ t('modal.accountColumn') }}</th>
            <th>{{ t('modal.errorColumn') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(item, index) in parsedErrors" :key="index">
            <td>{{ item.account ?? '-' }}</td>
            <td class="wrap">{{ item.error }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <template #footer>
      <el-button @click="emit('close')">{{ t('actions.close') }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed } from 'vue';

import { t, tBackend } from '../i18n';

const props = defineProps<{
  errorSummary: string | null;
  open: boolean;
}>();

const emit = defineEmits<{
  close: [];
}>();

const parsedErrors = computed(() => parseErrorSummary(props.errorSummary));

function parseErrorSummary(raw: string | null): Array<{ account: null | string; error: string }> {
  if (raw === null || raw.trim().length === 0) {
    return [{ account: null, error: '-' }];
  }

  const entries = raw
    .split(';')
    .map((entry) => entry.trim())
    .filter((entry) => entry.length > 0);

  if (entries.length === 0) {
    return [{ account: null, error: raw }];
  }

  return entries.map((entry) => {
    const separatorIndex = entry.indexOf(':');

    if (separatorIndex <= 0) {
      return { account: null, error: tBackend(entry) };
    }

    const account = entry.slice(0, separatorIndex).trim();
    const error = tBackend(entry.slice(separatorIndex + 1).trim());

    if (account.length === 0 || error.length === 0) {
      return { account: null, error: entry };
    }

    return { account, error };
  });
}

function handleVisibleChange(visible: boolean): void {
  if (!visible) {
    emit('close');
  }
}
</script>
