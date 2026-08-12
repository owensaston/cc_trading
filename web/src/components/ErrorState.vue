<script setup lang="ts">
defineProps<{ message: string }>();
defineEmits<{ retry: [] }>();
</script>
<template><div class="state-box error-state"><div class="state-icon">!</div><strong>加载失败</strong><p>{{ message }}</p><button class="button secondary" @click="$emit('retry')">重新加载</button></div></template>
