<script setup lang="ts">
withDefaults(defineProps<{ value: string | null | undefined; label?: string }>(), { label: undefined });
</script>
<template>
  <span :class="['status-badge', `status-${String(value || 'unknown').toLowerCase()}`]"><i />{{ label || value || 'UNKNOWN' }}</span>
</template>
