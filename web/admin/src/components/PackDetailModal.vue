<template>
  <el-dialog
    :model-value="open && pack !== null"
    :title="t('accounts.packs.detailTitle')"
    align-center
    append-to-body
    class="pack-detail-modal"
    width="min(640px, calc(100vw - 32px))"
    @update:model-value="handleVisibleChange"
  >
    <div v-if="pack !== null" class="pack-detail-body">
      <div class="pack-detail-field">
        <span class="pack-detail-label">{{ t('accounts.packs.nameLabel') }}</span>
        <span class="pack-detail-value pack-detail-name">
          {{ pack.name }}
          <span class="status-badge neutral pack-disabled-badge">
            {{ t(pack.enabled ? 'settings.status.enabled' : 'accounts.packs.disabled') }}
          </span>
        </span>
      </div>
      <div v-if="pack.description !== null && pack.description.length > 0" class="pack-detail-field">
        <span class="pack-detail-label">{{ t('accounts.packs.detailDescription') }}</span>
        <span class="pack-detail-value">{{ pack.description }}</span>
      </div>
      <div class="pack-detail-field">
        <span class="pack-detail-label">
          {{ t('accounts.packs.detailMembers', { count: pack.sources.length }) }}
        </span>
      </div>
      <EmptyState
        v-if="pack.sources.length === 0"
        :title="t('accounts.packs.detailEmptyTitle')"
        :description="t('accounts.packs.detailEmpty')"
      />
      <ul v-else class="pack-member-list pack-detail-members">
        <li v-for="source in pack.sources" :key="source.id" class="pack-detail-source-row">
          <span class="status-badge neutral source-type-badge">
            {{ t(platformBadge(source).key) }}
          </span>
          <span class="pack-member-name">{{ sourceLabel(source) }}</span>
          <span v-if="sourceSubtitle(source).length > 0" class="muted source-cell-subtitle">
            {{ sourceSubtitle(source) }}
          </span>
        </li>
      </ul>
    </div>
    <template #footer>
      <el-button @click="emit('close')">{{ t('actions.close') }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import type { SourcePackView } from '../api/admin-api';
import { t } from '../i18n';
import { platformBadge, sourceLabel, sourceSubtitle } from '../source-labels';
import EmptyState from './EmptyState.vue';

defineProps<{
  open: boolean;
  pack: SourcePackView | null;
}>();

const emit = defineEmits<{
  close: [];
}>();

function handleVisibleChange(visible: boolean): void {
  if (!visible) {
    emit('close');
  }
}
</script>
