<script setup lang="ts">
import * as echarts from "echarts";
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

export type CandleRow = {
  trade_date: string; open: string; high: string; low: string; close: string;
  volume: number; trading_status: string; limit_hit: string;
};
export type CandleMarker = {
  trade_date: string; kind: "order" | "fill" | "rejection"; label: string;
};

const props = defineProps<{ candles: CandleRow[]; markers?: CandleMarker[] }>();
const host = ref<HTMLElement>();
let chart: echarts.ECharts | undefined;
let inited = false;

const UP = "#f05c68";
const DOWN = "#28c788";
const CYAN = "#39b7d8";
const MUTED = "#617588";

function tryInit() {
  if (inited) return;
  const el = host.value;
  if (!el || !el.clientWidth || !el.clientHeight) return;
  chart = echarts.init(el);
  inited = true;
  render();
}

function render() {
  if (!chart) return;
  const dates = props.candles.map((candle) => candle.trade_date);
  const quote = (value: string) => Number(value);
  const kline = props.candles.map((candle) => [
    quote(candle.open), quote(candle.close), quote(candle.low), quote(candle.high),
  ]);
  const colors = props.candles.map((candle) =>
    quote(candle.close) >= quote(candle.open) ? UP : DOWN
  );
  const volumes = props.candles.map((candle, index) => ({
    value: candle.volume,
    itemStyle: { color: candle.trading_status === "suspended" ? "#33414e" : colors[index] },
  }));
  const markers = (props.markers || []).map((marker) => {
    const index = dates.indexOf(marker.trade_date);
    if (index < 0) return null;
    const high = quote(props.candles[index].high);
    const style = {
      order: { color: CYAN, symbol: "circle" },
      fill: { color: "#e0b341", symbol: "triangle" },
      rejection: { color: "#9a6bff", symbol: "rect" },
    }[marker.kind];
    return {
      coord: [marker.trade_date, high * 1.02],
      value: marker.label,
      symbol: style.symbol,
      symbolSize: 11,
      itemStyle: { color: style.color },
      label: { show: false },
    };
  }).filter((item) => item !== null);
  chart.setOption({
    backgroundColor: "transparent",
    tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
    legend: {
      data: ["K线", "成交量"],
      textStyle: { color: "#8194a6" },
    },
    grid: [
      { left: 60, right: 30, top: 40, height: "58%" },
      { left: 60, right: 30, top: "72%", height: "18%" },
    ],
    xAxis: [
      { type: "category", data: dates, boundaryGap: true, axisLabel: { color: MUTED }, gridIndex: 0 },
      { type: "category", data: dates, axisLabel: { show: false }, gridIndex: 1 },
    ],
    yAxis: [
      { scale: true, axisLabel: { color: MUTED }, splitLine: { lineStyle: { color: "#18232d" } }, gridIndex: 0 },
      { axisLabel: { color: MUTED }, splitLine: { show: false }, gridIndex: 1 },
    ],
    dataZoom: [
      { type: "inside", xAxisIndex: [0, 1], start: 0, end: 100 },
      { type: "slider", xAxisIndex: [0, 1], bottom: 6, height: 18, borderColor: "#18232d" },
    ],
    series: [
      {
        name: "K线", type: "candlestick", data: kline,
        itemStyle: { color: UP, color0: DOWN, borderColor: UP, borderColor0: DOWN },
        markPoint: { symbolSize: 11, data: markers },
      },
      { name: "成交量", type: "bar", data: volumes, xAxisIndex: 1, yAxisIndex: 1, barWidth: "60%" },
    ],
  });
}

function onResize() {
  tryInit();
  chart?.resize();
}

onMounted(async () => {
  await nextTick();
  tryInit();
  window.addEventListener("resize", onResize);
});

watch(() => [props.candles, props.markers], () => { if (chart) { render(); } }, { deep: true });

onBeforeUnmount(() => {
  window.removeEventListener("resize", onResize);
  chart?.dispose();
});
</script>

<template>
  <div ref="host" class="chart candle-chart" />
</template>
