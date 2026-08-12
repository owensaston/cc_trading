<script setup lang="ts">
import { uiLabel } from "../utils/labels";

withDefaults(defineProps<{ value: string | null | undefined; label?: string }>(), { label: undefined });
</script>
<template>
  <span :class="['status-badge', `status-${String(value || 'unknown').toLowerCase()}`]"><i />{{ label || uiLabel(value) }}</span>
</template>
