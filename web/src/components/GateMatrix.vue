<script setup lang="ts">
import StatusBadge from "./StatusBadge.vue";
defineProps<{ gates: Array<{ code?: string; passed?: boolean | null; actual?: unknown; threshold?: unknown }> }>();
</script>
<template>
  <div class="gate-matrix">
    <div v-for="gate in gates" :key="gate.code" class="gate-row"><StatusBadge :value="gate.passed === true ? 'PASS' : gate.passed === false ? 'FAIL' : 'RESEARCH'" /><span class="gate-name">{{ gate.code }}</span><span class="gate-value">{{ gate.actual ?? 'N/A' }} <em v-if="gate.threshold !== undefined">/ {{ gate.threshold }}</em></span></div>
  </div>
</template>
