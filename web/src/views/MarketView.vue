<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { api, experimentTradePoints, type BarsResponse, type Experiment, type TradePoint } from "../api";
import CandleChart, { type CandleMarker, type CandleRow } from "../components/CandleChart.vue";
import InstrumentPicker, { type PickerInstrument } from "../components/InstrumentPicker.vue";

type Snapshot = { data_snapshot_id: string; status: string; start_date: string; end_date: string };

const snapshots = ref<Snapshot[]>([]);
const instruments = ref<PickerInstrument[]>([]);
const experiments = ref<Experiment[]>([]);
const snapshotId = ref("");
const instrumentId = ref("");
const scope = ref<"bars" | "all">("bars");
const price = ref("actual");
const startDate = ref("");
const endDate = ref("");
const experimentId = ref("");
const bars = ref<BarsResponse | null>(null);
const markers = ref<CandleMarker[]>([]);
const loading = ref(false);
const error = ref("");

const candles = computed<CandleRow[]>(() =>
  (bars.value?.items || []).map((item) => ({
    trade_date: item.trade_date, open: item.open, high: item.high, low: item.low,
    close: item.close, volume: item.volume, trading_status: item.trading_status,
    limit_hit: item.limit_hit,
  }))
);

const selectedInstrument = computed<PickerInstrument | undefined>(() =>
  instruments.value.find((item) => item.instrument_id === instrumentId.value)
);

const noBarsForSelection = computed(() =>
  Boolean(instrumentId.value && bars.value && !bars.value.items.length)
);

async function loadSnapshots() {
  snapshots.value = (await api<{ items: Snapshot[] }>("/data/snapshots")).items;
  if (snapshots.value.length) {
    snapshotId.value = snapshots.value[0].data_snapshot_id;
    startDate.value = snapshots.value[0].start_date;
    endDate.value = snapshots.value[0].end_date;
    await onSnapshotChange();
  }
}

async function loadInstruments() {
  if (!snapshotId.value) return;
  instruments.value = (await api<{ items: PickerInstrument[] }>(
    `/data/snapshots/${snapshotId.value}/instruments${scope.value === "bars" ? "?with_bars=true" : ""}`
  )).items;
  if (instruments.value.length && !instruments.value.some((item) => item.instrument_id === instrumentId.value)) {
    instrumentId.value = instruments.value[0].instrument_id;
  }
  if (!instrumentId.value && instruments.value.length) {
    instrumentId.value = instruments.value[0].instrument_id;
  }
}

async function onSnapshotChange() {
  instruments.value = [];
  instrumentId.value = "";
  await loadInstruments();
}

async function loadBars() {
  error.value = "";
  if (!snapshotId.value || !instrumentId.value) return;
  loading.value = true;
  try {
    const params = new URLSearchParams({ instrument_id: instrumentId.value, price: price.value });
    if (startDate.value) params.set("start_date", startDate.value);
    if (endDate.value) params.set("end_date", endDate.value);
    bars.value = await api<BarsResponse>(`/data/snapshots/${snapshotId.value}/bars?${params}`);
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : "行情加载失败";
  } finally {
    loading.value = false;
  }
}

async function loadMarkers() {
  markers.value = [];
  if (!experimentId.value) return;
  const response = await experimentTradePoints(experimentId.value);
  if (response.data_snapshot_id !== snapshotId.value) {
    error.value = "实验使用的数据快照与当前行情快照不一致，已隐藏交易点位。";
    return;
  }
  markers.value = response.items
    .filter((point) => point.instrument_id === instrumentId.value)
    .map(toCandleMarker);
}

function toCandleMarker(point: TradePoint): CandleMarker {
  const event = point.event_type === "signal" ? "信号日" : point.event_type === "execution" ? "成交日" : "拒单";
  const action: Record<string, string> = {
    open: "开仓", add: "加仓", reduce: "减仓", close: "平仓",
    buy: "买入", sell: "卖出", unknown: "方向待确认",
  };
  return {
    trade_date: point.event_date,
    event_type: point.event_type,
    side: point.side,
    action: point.action,
    label: `${event} · ${action[point.action] || "方向待确认"}`,
    price: point.price,
    quantity: point.quantity,
    order_id: point.order_id,
    fill_id: point.fill_id,
    order_status: point.order_status,
    rejection_code: point.rejection_code,
  };
}

watch([experimentId, instrumentId, snapshotId], loadMarkers);
watch([instrumentId, price, startDate, endDate], loadBars);
watch(scope, loadInstruments);

onMounted(async () => {
  await loadSnapshots();
  experiments.value = (await api<{ items: Experiment[] }>("/experiments")).items;
});
</script>

<template>
  <section class="page-head">
    <div><h2>行情研究</h2><p>K 线、成交量与市场状态全部来自同一不可变数据快照；实验标记区分信号日与 T+1 执行日。</p></div>
  </section>
  <div class="panel controls">
    <div class="field">
      <label for="snapshot-select">数据快照</label>
      <select id="snapshot-select" v-model="snapshotId" @change="onSnapshotChange">
        <option v-for="s in snapshots" :key="s.data_snapshot_id" :value="s.data_snapshot_id">{{ s.data_snapshot_id.slice(0, 18) }}…</option>
      </select>
    </div>
    <div class="field">
      <label for="instrument-picker">证券</label>
      <InstrumentPicker id="instrument-picker" :instruments="instruments" v-model="instrumentId" />
      <label class="scope-toggle">
        <input type="checkbox" :checked="scope === 'all'" @change="scope = ($event.target as HTMLInputElement).checked ? 'all' : 'bars'" />
        显示全部证券（{{ scope === "all" ? instruments.length : "仅行情" }}）
      </label>
    </div>
    <div class="field">
      <label for="price-mode">价格模式</label>
      <select id="price-mode" v-model="price">
        <option value="actual">实际价格</option>
        <option value="qfq">前复权</option>
        <option value="hfq">后复权</option>
      </select>
    </div>
    <div class="field">
      <label for="start-date">开始日期</label>
      <input id="start-date" v-model="startDate" type="date" />
    </div>
    <div class="field">
      <label for="end-date">结束日期</label>
      <input id="end-date" v-model="endDate" type="date" />
    </div>
    <div class="field">
      <label for="experiment-select">叠加实验标记</label>
      <select id="experiment-select" v-model="experimentId">
        <option value="">不叠加</option>
        <option v-for="e in experiments" :key="e.experiment_id" :value="e.experiment_id">{{ e.experiment_id.slice(0, 18) }}…</option>
      </select>
    </div>
  </div>
  <p v-if="error" class="error">{{ error }}</p>
  <div class="panel">
    <div class="section-title">
      <h3>
        {{ selectedInstrument ? `${selectedInstrument.local_code}.${selectedInstrument.exchange} ${selectedInstrument.name}` : "—" }}
        · {{ price === "actual" ? "实际价格" : price === "qfq" ? "前复权" : "后复权" }}
      </h3>
      <span v-if="bars?.instrument" class="legend">
        <i v-if="bars.instrument.is_st" class="dot st" /> ST
        <i class="dot cyan" /> 信号日(订单) <i class="dot amber" /> T+1 执行日(成交) <i class="dot purple" /> 拒单
      </span>
    </div>
    <div v-if="loading" class="empty">加载中…</div>
    <CandleChart v-else-if="candles.length" :candles="candles" :markers="markers" />
    <div v-else-if="noBarsForSelection" class="empty">该证券在该快照中无日 K 数据</div>
    <div v-else class="empty">无行情数据（检查快照覆盖窗口与停牌状态）</div>
  </div>
</template>

<style scoped>
.controls { display: flex; flex-wrap: wrap; gap: 14px; margin-bottom: 18px; }
.controls .field { display: grid; gap: 6px; min-width: 150px; }
.controls label { color: var(--muted); font-size: 11px; }
.controls select, .controls input { appearance: auto; background: var(--surface); border: 1px solid var(--line); color: var(--text); padding: 7px 9px; border-radius: 7px; color-scheme: light; }
.controls select option { background: var(--surface); color: var(--text); }
:global(html.dark) .controls select, :global(html.dark) .controls input { color-scheme: dark; }
.scope-toggle { display: flex; gap: 6px; align-items: center; font-size: 11px; color: var(--muted); }
.scope-toggle input { accent-color: var(--primary-2); }
.legend { display: flex; gap: 10px; align-items: center; font-size: 11px; color: var(--muted); }
.dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; }
.dot.cyan { background: var(--primary-2); }
.dot.amber { background: #e0b341; }
.dot.purple { background: #9a6bff; }
.dot.st { background: var(--danger); }
.candle-chart { height: 520px; }
</style>
