<script setup lang="ts">
import { lifecycleLabel } from "../utils/labels";

const props = defineProps<{ current?: string }>();
const stages = ["IDEA", "RESEARCH", "BACKTEST", "VALIDATED", "SHADOW", "PAPER"];
const index = () => Math.max(stages.indexOf(props.current || "RESEARCH"), 0);
</script>
<template>
  <div class="lifecycle-stepper" role="list" aria-label="策略生命周期">
    <div v-for="(stage, stageIndex) in stages" :key="stage" :class="['lifecycle-step', { active: stage === current, complete: stageIndex < index() }]" role="listitem"><span>{{ stageIndex < index() ? '✓' : stageIndex + 1 }}</span><small>{{ lifecycleLabel(stage) }}</small></div>
  </div>
</template>
