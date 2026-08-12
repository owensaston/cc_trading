<script setup lang="ts">
defineProps<{ label: string; value: string | number; hint?: string; tone?: "default" | "positive" | "warning" | "danger" }>();
</script>
<template>
  <article :class="['metric-card', tone || 'default']"><div class="metric-label">{{ label }}</div><strong>{{ value }}</strong><small v-if="hint">{{ hint }}</small></article>
</template>
