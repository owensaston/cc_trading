<script setup lang="ts">
import * as echarts from "echarts";
import { nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { api, type Comparison } from "../api";
import { formatMetricValue, metricLabel } from "../utils/labels";

const route = useRoute();
const comparison = ref<Comparison | null>(null);
const error = ref("");
const host = ref<HTMLElement>();
let chart: echarts.ECharts | undefined;

const palette = ["#f05c68", "#39b7d8", "#28c788", "#e0b341", "#9a6bff", "#4fc3f7"];

onMounted(async () => {
  const ids = String(route.query.ids || "");
  if (!ids) {
    error.value = "缺少实验 ID 参数";
    return;
  }
  try {
    comparison.value = await api<Comparison>(`/experiments/compare?ids=${encodeURIComponent(ids)}`);
    await nextTick();
    chart = echarts.init(host.value!);
    const series = comparison.value.experiments.map((experiment, index) => ({
      name: experiment.experiment_id.slice(0, 14),
      type: "line" as const,
      showSymbol: false,
      data: comparison.value!.series[experiment.experiment_id],
      lineStyle: { color: palette[index % palette.length], width: 2 },
      itemStyle: { color: palette[index % palette.length] },
    }));
    chart.setOption({
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      legend: { textStyle: { color: "#8194a6" } },
      grid: { left: 55, right: 25, top: 45, bottom: 35 },
      xAxis: { type: "category", data: comparison.value.dates, axisLabel: { color: "#617588" } },
      yAxis: { type: "value", scale: true, axisLabel: { color: "#617588" }, splitLine: { lineStyle: { color: "#18232d" } } },
      series,
    });
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : "对比加载失败";
  }
});

onBeforeUnmount(() => chart?.dispose());
</script>

<template>
  <section class="page-head">
    <div><h2>实验对比</h2><p>净值曲线按共同交易日对齐；指标值来自封存的确定性明细。</p></div>
  </section>
  <p v-if="error" class="error">{{ error }}</p>
  <div v-if="comparison" class="panel">
    <div class="section-title"><h3>归一化净值曲线</h3><span>{{ comparison.dates.length }} 个共同交易日</span></div>
    <div ref="host" class="chart" style="height: 420px" />
  </div>
  <div v-if="comparison" class="spacer" />
  <div v-if="comparison" class="panel">
    <div class="section-title"><h3>指标对照</h3><span>确定性结果</span></div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr><th>实验</th><th>确定性哈希</th><th v-for="key in Object.keys(comparison.experiments[0]?.metrics || {})" :key="key">{{ metricLabel(key) }}</th></tr>
        </thead>
        <tbody>
          <tr v-for="experiment in comparison.experiments" :key="experiment.experiment_id">
            <td><router-link class="link" :to="`/experiments/${experiment.experiment_id}`">{{ experiment.experiment_id }}</router-link></td>
            <td>{{ experiment.deterministic_result_hash.slice(0, 16) }}…</td>
            <td v-for="(_, key) in experiment.metrics" :key="key">{{ formatMetricValue(key, experiment.metrics[key]) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
