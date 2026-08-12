<script setup lang="ts">
defineProps<{ title?: string; message?: string }>();
</script>
<template><div class="state-box empty-state"><div class="state-icon">—</div><strong>{{ title || '暂无数据' }}</strong><p>{{ message || '当前范围内还没有可展示的记录。' }}</p><slot /></div></template>
