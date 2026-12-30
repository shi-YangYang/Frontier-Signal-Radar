<script setup lang="ts" generic="T extends string">
interface SelectOption<V extends string = string> {
  label: string;
  value: V;
}

const props = defineProps<{
  ariaLabel?: string;
  disabled?: boolean;
  modelValue: T;
  options: SelectOption<T>[];
}>();

const emit = defineEmits<{
  (event: 'update:modelValue', value: T): void;
}>();

function handleUpdate(value: unknown): void {
  emit('update:modelValue', value as T);
}
</script>

<template>
  <el-select
    class="select-control"
    :aria-label="ariaLabel"
    :disabled="disabled"
    :model-value="modelValue"
    :teleported="true"
    @update:model-value="handleUpdate"
  >
    <el-option v-for="option in options" :key="option.value" :label="option.label" :value="option.value" />
  </el-select>
</template>
