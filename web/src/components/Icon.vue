<script setup lang="ts">
import { computed } from "vue";

const props = withDefaults(defineProps<{ name: string; size?: number }>(), { size: 18 });

const paths: Record<string, string[]> = {
  grid: ["M4 4h6v6H4z", "M14 4h6v6h-6z", "M4 14h6v6H4z", "M14 14h6v6h-6z"],
  database: ["M4 6c0-1.1 3.6-2 8-2s8 .9 8 2-3.6 2-8 2-8-.9-8-2Z", "M4 6v6c0 1.1 3.6 2 8 2s8-.9 8-2V6", "M4 12v6c0 1.1 3.6 2 8 2s8-.9 8-2v-6"],
  chart: ["M4 19V5", "M4 19h16", "m7 15 3-4 3 2 4-6"],
  code: ["m8 9-3 3 3 3", "m16 9 3 3-3 3", "m-3-5-2 8"],
  flask: ["M9 3h6", "M10 3v6l-5.5 9.5A1 1 0 0 0 5.4 20h13.2a1 1 0 0 0 .9-1.5L14 9V3", "M7.8 16h8.4"],
  layers: ["m12 3 8 4-8 4-8-4 8-4Z", "m4 12 8 4 8-4", "m-16 5 8 4 8-4"],
  wallet: ["M4 7h16v12H4z", "M4 7V5h13", "M16 13h4"],
  activity: ["M3 12h4l2-7 4 14 2-7h6"],
  tasks: ["M5 5h14v14H5z", "m8 12 2 2 5-5"],
  sun: ["M12 3v2", "M12 19v2", "m4.2-14.2 1.4 1.4", "m-11.2 11.2 1.4 1.4", "M21 12h-2", "M5 12H3", "m16.2 4.2-1.4-1.4", "m-11.2-11.2-1.4-1.4", "a5 5 0 1 0 0 10 5 5 0 0 0 0-10Z"],
  moon: ["M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5 8.5 8.5 0 1 0 20.5 14.5Z"],
  menu: ["M4 6h16", "M4 12h16", "M4 18h16"],
  plus: ["M12 5v14", "M5 12h14"],
  arrow: ["M5 12h14", "m13 6 6 6-6 6"],
  chevron: ["m7 10 5 5 5-5"],
  shield: ["M12 3 20 6v5c0 5-3.4 8.1-8 10-4.6-1.9-8-5-8-10V6l8-3Z", "m9 12 2 2 4-4"],
  alert: ["M12 3 2.5 20h19L12 3Z", "M12 9v4", "M12 17h.01"],
  search: ["m20 20-4.2-4.2", "a6 6 0 1 0-8.5-8.5 6 6 0 0 0 8.5 8.5Z"],
  logout: ["M10 5H5v14h5", "m14 8 4 4-4 4", "M8 12h10"],
  close: ["m6 6 12 12", "m18 6-12 12"],
};

const iconPaths = computed(() => paths[props.name] || paths.grid);
</script>

<template>
  <svg class="icon" :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path v-for="path in iconPaths" :key="path" :d="path" />
  </svg>
</template>
