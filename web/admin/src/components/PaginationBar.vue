<template>
  <div v-if="pagination.total > 0" class="pagination">
    <span class="page-info">
      {{ t('pagination.summary', {
        page: pagination.page,
        pageSize: pagination.pageSize,
        total: pagination.total,
        totalPages: pagination.totalPages,
      }) }}
    </span>
    <el-pagination
      :current-page="pagination.page"
      :disabled="busy"
      :page-size="pagination.pageSize"
      :pager-count="5"
      :total="pagination.total"
      background
      layout="prev, pager, next"
      @current-change="handleCurrentChange"
    />
  </div>
</template>

<script setup lang="ts">
import type { AdminPagination } from '../api/admin-api';
import { t } from '../i18n';

const props = defineProps<{
  busy?: boolean;
  pagination: AdminPagination;
}>();

const emit = defineEmits<{
  changePage: [page: number];
  invalidPage: [];
}>();

function handleCurrentChange(page: number): void {
  if (
    props.busy ||
    page < 1 ||
    page > props.pagination.totalPages ||
    page === props.pagination.page
  ) {
    return;
  }

  emit('changePage', page);
}
</script>
