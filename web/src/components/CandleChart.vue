<script setup lang="ts">
import * as echarts from "echarts";
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

export type CandleRow = {
  trade_date: string; open: string; high: string; low: string; close: string;
  volume: number; trading_status: string; limit_hit: string;
};
export type CandleMarker = {
  trade_date: string;
  event_type: "signal" | "execution" | "rejection";
  side?: "buy" | "sell" | null;
  action?: "open" | "add" | "reduce" | "close" | "buy" | "sell" | "unknown";
  label: string;
  price?: string | null;
  quantity?: number | null;
  order_id?: string | null;
  fill_id?: string | null;
  order_status?: string | null;
  rejection_code?: string | null;
};

const props = defineProps<{ candles: CandleRow[]; markers?: CandleMarker[] }>();
const host = ref<HTMLElement>();
let chart: echarts.ECharts | undefined;
let inited = false;

const FALLBACK = {
  up: "#dc4758", down: "#16805a", primary: "#2563eb", danger: "#c0393f",
  rejection: "#7c3aed", muted: "#64748b", line: "#dbe3ec", surface: "#ffffff", text: "#0f172a",
};

function cssToken(name: string, fallback: string): string {
  if (typeof document === "undefined") return fallback;
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}

function chartColors() {
  return {
    up: cssToken("--danger", FALLBACK.up),
    down: cssToken("--success", FALLBACK.down),
    primary: cssToken("--primary-2", FALLBACK.primary),
    danger: cssToken("--danger", FALLBACK.danger),
    rejection: "#7c3aed",
    muted: cssToken("--muted", FALLBACK.muted),
    line: cssToken("--line", FALLBACK.line),
    surface: cssToken("--surface", FALLBACK.surface),
    text: cssToken("--text", FALLBACK.text),
  };
}

function toNumber(value: string | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function tryInit() {
  if (inited) return;
  const el = host.value;
  if (!el || !el.clientWidth || !el.clientHeight) return;
  chart = echarts.init(el);
  inited = true;
  render();
}

function markerPosition(marker: CandleMarker, candle: CandleRow, index: number) {
  const high = toNumber(candle.high) ?? 0;
  const low = toNumber(candle.low) ?? 0;
  const price = toNumber(marker.price);
  const isSell = marker.side === "sell" || marker.action === "close" || marker.action === "reduce";
  const fallback = isSell ? high * 1.02 : low * 0.98;
  const offset = (high - low || Math.max(high, 1) * 0.01) * (index % 3) * 0.04;
  return price ?? (isSell ? fallback + offset : fallback - offset);
}

function markerStyle(marker: CandleMarker, colors: ReturnType<typeof chartColors>) {
  if (marker.event_type === "rejection") {
    return { color: colors.rejection, symbol: "rect", borderColor: colors.rejection, borderWidth: 1 };
  }
  const isSell = marker.side === "sell" || marker.action === "close" || marker.action === "reduce";
  const color = isSell ? colors.danger : colors.primary;
  return {
    color: marker.event_type === "signal" ? "transparent" : color,
    borderColor: color,
    borderWidth: 2,
    borderType: marker.event_type === "signal" ? "dashed" : "solid",
    symbol: isSell ? "triangle" : "triangle",
    symbolRotate: isSell ? 180 : 0,
  };
}

function markerTooltip(marker: CandleMarker): string {
  const fields = [marker.label];
  if (marker.price) fields.push(`价格 ${marker.price}`);
  if (marker.quantity !== null && marker.quantity !== undefined) fields.push(`数量 ${marker.quantity}`);
  if (marker.rejection_code) fields.push(`原因 ${marker.rejection_code}`);
  return fields.join(" · ");
}

function render() {
  if (!chart) return;
  const colors = chartColors();
  const dates = props.candles.map((candle) => candle.trade_date);
  const quote = (value: string) => Number(value);
  const kline = props.candles.map((candle) => [
    quote(candle.open), quote(candle.close), quote(candle.low), quote(candle.high),
  ]);
  const candleColors = props.candles.map((candle) =>
    quote(candle.close) >= quote(candle.open) ? colors.up : colors.down
  );
  const markerPoints = (props.markers || []).map((marker, markerIndex) => {
    const index = dates.indexOf(marker.trade_date);
    if (index < 0) return null;
    const style = markerStyle(marker, colors);
    return {
      coord: [marker.trade_date, markerPosition(marker, props.candles[index], markerIndex)],
      value: markerTooltip(marker),
      symbol: style.symbol,
      symbolRotate: style.symbolRotate,
      symbolSize: marker.event_type === "rejection" ? 10 : 12,
      itemStyle: style,
      label: { show: false },
      tooltip: { formatter: markerTooltip(marker) },
    };
  }).filter((item) => item !== null);
  chart.setOption({
    backgroundColor: "transparent",
    animation: false,
    tooltip: {
      trigger: "axis", axisPointer: { type: "cross" },
      backgroundColor: colors.surface, borderColor: colors.line, textStyle: { color: colors.text },
    },
    legend: {
      data: ["K线", "成交量"], textStyle: { color: colors.muted },
    },
    grid: [
      { left: 60, right: 30, top: 40, height: "58%" },
      { left: 60, right: 30, top: "72%", height: "18%" },
    ],
    xAxis: [
      { type: "category", data: dates, boundaryGap: true, axisLabel: { color: colors.muted }, gridIndex: 0 },
      { type: "category", data: dates, axisLabel: { show: false }, gridIndex: 1 },
    ],
    yAxis: [
      { scale: true, axisLabel: { color: colors.muted }, splitLine: { lineStyle: { color: colors.line } }, gridIndex: 0 },
      { axisLabel: { color: colors.muted }, splitLine: { show: false }, gridIndex: 1 },
    ],
    dataZoom: [
      { type: "inside", xAxisIndex: [0, 1], start: 0, end: 100 },
      { type: "slider", xAxisIndex: [0, 1], bottom: 6, height: 18, borderColor: colors.line },
    ],
    series: [
      {
        name: "K线", type: "candlestick", data: kline,
        itemStyle: { color: colors.up, color0: colors.down, borderColor: colors.up, borderColor0: colors.down },
        markPoint: { symbolSize: 12, data: markerPoints },
      },
      { name: "成交量", type: "bar", data: props.candles.map((candle, index) => ({
        value: candle.volume,
        itemStyle: { color: candle.trading_status === "suspended" ? colors.muted : candleColors[index] },
      })), xAxisIndex: 1, yAxisIndex: 1, barWidth: "60%" },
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

watch(() => [props.candles, props.markers], () => { if (chart) render(); }, { deep: true });

onBeforeUnmount(() => {
  window.removeEventListener("resize", onResize);
  chart?.dispose();
});
</script>

<template>
  <div ref="host" class="chart candle-chart" aria-label="K线与策略交易点位图" role="img" />
</template>
