<script setup lang="ts">
defineProps<{ events: Array<Record<string, any>> }>();
</script>
<template><div class="audit-timeline"><div v-for="event in events" :key="event.event_id" class="audit-event"><i /><div><strong>{{ event.from_status }} → {{ event.to_status }}</strong><p>{{ event.reason }}</p><small>{{ event.occurred_at_utc }}</small></div></div><div v-if="!events.length" class="muted">暂无审计事件</div></div></template>
