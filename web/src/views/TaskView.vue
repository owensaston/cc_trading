<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import {
  api,
  experimentTradePoints,
  type BarsResponse,
  type Task,
  type TradePoint,
  type TradePointsResponse,
} from "../api";
import CandleChart, { type CandleMarker, type CandleRow } from "../components/CandleChart.vue";
import EmptyState from "../components/EmptyState.vue";
import ErrorState from "../components/ErrorState.vue";
import { taskTypeLabel, uiLabel } from "../utils/labels";

const route = useRoute();
const task = ref<Task>();
const logs = ref<string[]>([]);
const source = ref<EventSource>();
const lastId = ref(0);
const storageKey = `quant-sse-${route.params.id}`;
const tradePoints = ref<TradePointsResponse>();
const selectedInstrument = ref("");
const bars = ref<BarsResponse>();
const tradePointsLoading = ref(false);
const tradePointsError = ref("");
const barsError = ref("");
const barsLoading = ref(false);
let loadedExperimentId = "";

const isTradePointTask = computed(() => ["backtest", "replay"].includes(task.value?.task_type || ""));
const selectedPoints = computed<TradePoint[]>(() =>
  (tradePoints.value?.items || []).filter((item) => item.instrument_id === selectedInstrument.value)
);
const candles = computed<CandleRow[]>(() => (bars.value?.items || []).map((item) => ({
  trade_date: item.trade_date, open: item.open, high: item.high, low: item.low,
  close: item.close, volume: item.volume, trading_status: item.trading_status,
  limit_hit: item.limit_hit,
})));
const markers = computed<CandleMarker[]>(() => selectedPoints.value.map((point) => ({
  trade_date: point.event_date,
  event_type: point.event_type,
  side: point.side,
  action: point.action,
  label: pointLabel(point),
  price: point.price,
  quantity: point.quantity,
  order_id: point.order_id,
  fill_id: point.fill_id,
  order_status: point.order_status,
  rejection_code: point.rejection_code,
})));
const chartSummary = computed(() => {
  if (!selectedPoints.value.length) return "当前证券没有策略交易点位。";
  return selectedPoints.value.map((point) => {
    const price = point.price ? `，价格 ${point.price}` : "";
    const quantity = point.quantity === null ? "" : `，数量 ${point.quantity}`;
    return `${point.event_date} ${pointLabel(point)}${price}${quantity}`;
  }).join("；");
});

function pointLabel(point: TradePoint): string {
  const side = point.side === "buy" ? "买入" : point.side === "sell" ? "卖出" : "方向未知";
  const action: Record<string, string> = {
    open: "开仓", add: "加仓", reduce: "减仓", close: "平仓",
    buy: "买入", sell: "卖出", unknown: "方向待确认",
  };
  const event = point.event_type === "signal" ? "信号日" : point.event_type === "execution" ? "成交日" : "拒单";
  return `${event} · ${action[point.action] || "方向待确认"}${point.event_type === "rejection" ? ` · ${point.rejection_code || "未提供原因"}` : ` · ${side}`}`;
}

function resetTradePoints() {
  tradePoints.value = undefined;
  selectedInstrument.value = "";
  bars.value = undefined;
  loadedExperimentId = "";
  tradePointsError.value = "";
  barsError.value = "";
}

async function loadTradePoints() {
  const experimentId = task.value?.experiment_id;
  if (!isTradePointTask.value || task.value?.status !== "completed" || !experimentId) {
    resetTradePoints();
    return;
  }
  if (loadedExperimentId === experimentId && tradePoints.value) return;
  loadedExperimentId = experimentId;
  tradePointsLoading.value = true;
  tradePointsError.value = "";
  try {
    tradePoints.value = await experimentTradePoints(experimentId);
    selectedInstrument.value = tradePoints.value.instruments[0]?.instrument_id || "";
    if (!selectedInstrument.value) bars.value = undefined;
  } catch (caught) {
    tradePointsError.value = caught instanceof Error ? caught.message : "交易点位加载失败";
  } finally {
    tradePointsLoading.value = false;
  }
}

async function loadBars() {
  bars.value = undefined;
  barsError.value = "";
  if (!tradePoints.value?.data_snapshot_id || !selectedInstrument.value) return;
  barsLoading.value = true;
  try {
    bars.value = await api<BarsResponse>(
      `/data/snapshots/${tradePoints.value.data_snapshot_id}/bars?instrument_id=${encodeURIComponent(selectedInstrument.value)}&price=actual`
    );
  } catch (caught) {
    barsError.value = caught instanceof Error ? caught.message : "K线加载失败";
  } finally {
    barsLoading.value = false;
  }
}

async function load() {
  task.value = await api<Task>(`/tasks/${route.params.id}`);
  await loadTradePoints();
}

function connect() {
  lastId.value = Number(sessionStorage.getItem(storageKey) || 0);
  const url = `/api/v1/tasks/${route.params.id}/events?after=${lastId.value || 0}`;
  source.value = new EventSource(url);
  const handleEvent = (event: Event) => {
    const message = event as MessageEvent;
    lastId.value = Number(message.lastEventId || lastId.value);
    sessionStorage.setItem(storageKey, String(lastId.value));
    logs.value.push(message.data);
    void load();
  };
  source.value.onmessage = handleEvent;
  for (const name of ["task.queued", "task.claimed", "task.running", "runner.started", "runner.completed", "task.completed", "task.failed", "task.cancelled", "strategy.log"]) {
    source.value.addEventListener(name, handleEvent);
    source.value.addEventListener(name, () => {
      if (["task.completed", "task.failed", "task.cancelled"].includes(name)) source.value?.close();
    });
  }
  source.value.onerror = () => {
    // EventSource 自动重连，并携带浏览器记录的 Last-Event-ID。
  };
}

async function cancel() {
  await api(`/tasks/${route.params.id}/cancel`, { method: "POST" });
  await load();
}

watch(selectedInstrument, () => { void loadBars(); });
onMounted(async () => { await load(); connect(); });
onBeforeUnmount(() => source.value?.close());
</script>

<template>
  <section class="page-head">
    <div><h2>任务 {{ String(route.params.id).slice(0, 12) }}</h2><p>持久事件流支持断线恢复；回测与重放完成后可在 K 线上核对策略交易点位。</p></div>
    <button v-if="task && !['completed', 'failed', 'cancelled'].includes(task.status)" class="button danger" @click="cancel">取消任务</button>
  </section>
  <div class="grid grid-4">
    <article class="metric"><label>状态</label><strong style="font-size:18px">{{ uiLabel(task?.status || "loading") }}</strong></article>
    <article class="metric"><label>阶段</label><strong style="font-size:18px">{{ uiLabel(task?.phase || "unknown") }}</strong></article>
    <article class="metric"><label>类型</label><strong style="font-size:18px">{{ taskTypeLabel(task?.task_type || "backtest") }}</strong></article>
    <article class="metric"><label>结果</label><router-link v-if="task?.experiment_id" class="link" :to="`/experiments/${task.experiment_id}`">打开实验 →</router-link><strong v-else style="font-size:15px">等待生成</strong></article>
  </div>
  <div class="spacer" />
  <div class="progress"><i :style="{ width: `${task?.progress || 0}%` }" /></div>
  <div class="spacer" />

  <section v-if="isTradePointTask" class="panel trade-points-panel" aria-labelledby="trade-points-title">
    <div class="section-title">
      <div><h3 id="trade-points-title">策略交易点位</h3><p class="muted">信号日来自订单创建日；成交日来自 T+1 实际撮合结果。</p></div>
      <select v-if="tradePoints?.instruments.length" v-model="selectedInstrument" aria-label="选择交易证券">
        <option v-for="instrument in tradePoints.instruments" :key="instrument.instrument_id" :value="instrument.instrument_id">{{ instrument.instrument_id }} · {{ instrument.point_count }} 个点位</option>
      </select>
    </div>
    <div v-if="tradePointsLoading" class="state-box"><strong>正在加载交易点位</strong><p>正在校验实验产物并读取不可变数据快照。</p></div>
    <ErrorState v-else-if="tradePointsError" :message="tradePointsError" @retry="loadTradePoints" />
    <EmptyState v-else-if="task?.status === 'failed'" title="任务执行失败" message="任务未生成可用于展示交易点位的实验结果，请先查看下方任务错误与事件日志。" />
    <EmptyState v-else-if="task?.status === 'cancelled'" title="任务已取消" message="任务已取消，因此没有可展示的策略交易点位。" />
    <EmptyState v-else-if="task?.status === 'completed' && !task?.experiment_id" title="暂无实验结果" message="任务已完成但未关联实验产物，暂时无法展示交易点位。" />
    <EmptyState v-else-if="task?.status !== 'completed'" title="任务完成后生成交易点位" message="任务运行期间只展示进度和事件；完成后将显示信号、成交和拒单。" />
    <EmptyState v-else-if="tradePoints && !tradePoints.total" title="暂无交易点位" message="当前策略在本次窗口内没有生成订单或成交。" />
    <template v-else-if="tradePoints">
      <p class="chart-summary" role="status">{{ chartSummary }}</p>
      <p v-if="barsError" class="error">{{ barsError }}</p>
      <div v-else-if="barsLoading" class="state-box"><strong>正在加载K线</strong><p>正在读取实验对应的数据快照。</p></div>
      <CandleChart v-else-if="candles.length" :candles="candles" :markers="markers" />
      <EmptyState v-else title="暂无K线数据" message="当前证券在实验数据快照中没有可展示的日K数据。" />
      <div class="trade-point-legend" aria-label="交易点位图例">
        <span class="legend-item buy"><i /> 买入 / 开仓</span>
        <span class="legend-item sell"><i /> 卖出 / 平仓</span>
        <span class="legend-item signal"><i /> 信号日</span>
        <span class="legend-item rejection"><i /> 拒单</span>
      </div>
      <div class="table-wrap trade-points-table">
        <table v-if="selectedPoints.length">
          <thead><tr><th>日期</th><th>事件</th><th>动作</th><th>数量</th><th>价格</th><th>持仓变化</th><th>状态</th></tr></thead>
          <tbody>
            <tr v-for="point in selectedPoints" :key="`${point.event_type}-${point.order_id}-${point.fill_id}-${point.event_date}`">
              <td>{{ point.event_date }}</td><td>{{ point.event_type === "signal" ? "信号日" : point.event_type === "execution" ? "成交日" : "拒单" }}</td><td>{{ pointLabel(point) }}</td><td>{{ point.quantity ?? "—" }}</td><td>{{ point.price ?? "—" }}</td><td>{{ point.position_before === null ? "—" : `${point.position_before} → ${point.position_after ?? "?"}` }}</td><td>{{ uiLabel(point.order_status || "unknown") }}<span v-if="point.rejection_code"> · {{ point.rejection_code }}</span></td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </section>
  <div v-if="isTradePointTask" class="spacer" />
  <div class="panel">
    <div class="section-title"><h3>任务事件与策略日志</h3><span>SSE · 最近事件 ID {{ lastId || "0" }}</span></div>
    <div class="terminal">{{ logs.join("\n") || "等待事件…" }}</div>
    <p v-if="task?.error" class="error">{{ task.error.summary }}</p>
  </div>
</template>

<style scoped>
.trade-points-panel .section-title { align-items: flex-start; }
.trade-points-panel .section-title h3 { margin-bottom: 5px; }
.trade-points-panel select { min-height: 38px; min-width: 240px; border: 1px solid var(--line); border-radius: 7px; background: var(--surface); color: var(--text); padding: 8px 10px; }
.chart-summary { margin: 0 0 12px; color: var(--muted); font-size: 12px; line-height: 1.6; }
.trade-point-legend { display: flex; flex-wrap: wrap; gap: 12px; margin: 12px 0 16px; color: var(--muted); font-size: 11px; }
.legend-item { display: inline-flex; align-items: center; gap: 6px; }
.legend-item i { display: inline-block; width: 9px; height: 9px; border: 2px solid currentColor; transform: rotate(45deg); }
.legend-item.buy { color: var(--primary-2); }
.legend-item.sell { color: var(--danger); }
.legend-item.signal { color: var(--muted); }
.legend-item.signal i { border-style: dashed; }
.legend-item.rejection { color: #7c3aed; }
.legend-item.rejection i { border-radius: 2px; transform: none; }
.trade-points-table table { min-width: 780px; }
@media (max-width: 760px) {
  .trade-points-panel .section-title { flex-direction: column; }
  .trade-points-panel select { width: 100%; min-width: 0; }
}
</style>
