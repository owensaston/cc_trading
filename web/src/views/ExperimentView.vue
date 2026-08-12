<script setup lang="ts">
import * as echarts from "echarts";
import { nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api, archiveKey, idempotent, replayKey, type ArchiveAttempt, type Experiment, type ReplayRecord } from "../api";
import { artifactLabel, factLabel, formatMetricValue, metricLabel, uiLabel } from "../utils/labels";

const route = useRoute();
const router = useRouter();
const experiment = ref<Experiment>();
const curve = ref<Record<string, string>[]>([]);
const host = ref<HTMLElement>();
const tab = ref("orders");
const rows = ref<Record<string, unknown>[]>([]);
const replays = ref<ReplayRecord[]>([]);
const attempts = ref<ArchiveAttempt[]>([]);
const actionError = ref("");
let chart: echarts.ECharts | undefined;
const tabs = ["positions", "orders", "fills", "rejections", "ledger", "journal"];

async function loadTab() {
  rows.value = (await api<{ items: Record<string, unknown>[] }>(
    `/experiments/${route.params.id}/artifacts/${tab.value}`
  )).items;
}

async function replay() {
  actionError.value = "";
  try {
    const task = await idempotent<{ task_id: string }>(
      `/experiments/${route.params.id}/replay`, replayKey(String(route.params.id))
    );
    await router.push(`/tasks/${task.task_id}`);
  } catch (caught) {
    actionError.value = caught instanceof Error ? caught.message : "重放失败";
  }
}

async function archive() {
  actionError.value = "";
  try {
    await idempotent<{ task_id: string }>(
      `/experiments/${route.params.id}/archive`, archiveKey(String(route.params.id))
    );
    await load();
  } catch (caught) {
    actionError.value = caught instanceof Error ? caught.message : "归档失败";
  }
}

async function load() {
  experiment.value = await api<Experiment>(`/experiments/${route.params.id}`);
  replays.value = (await api<{ items: ReplayRecord[] }>(
    `/experiments/${route.params.id}/replays`
  )).items;
  attempts.value = (await api<{ items: ArchiveAttempt[] }>(
    `/experiments/${route.params.id}/archive-attempts`
  )).items;
  curve.value = (await api<{ items: Record<string, string>[] }>(
    `/experiments/${route.params.id}/curve`
  )).items;
  await nextTick();
  chart = echarts.init(host.value!);
  chart.setOption({
    backgroundColor: "transparent",
    tooltip: { trigger: "axis" },
    legend: { textStyle: { color: "#8194a6" }, data: ["策略净值", "510300 ETF代理"] },
    grid: { left: 50, right: 25, top: 45, bottom: 35 },
    xAxis: { type: "category", data: curve.value.map((v) => v.trade_date), axisLabel: { color: "#617588" } },
    yAxis: { type: "value", scale: true, axisLabel: { color: "#617588" }, splitLine: { lineStyle: { color: "#18232d" } } },
    series: [
      { name: "策略净值", type: "line", showSymbol: false, data: curve.value.map((v) => v.strategy_equity), lineStyle: { color: "#e65e69", width: 2 } },
      { name: "510300 ETF代理", type: "line", showSymbol: false, data: curve.value.map((v) => v.benchmark_equity), lineStyle: { color: "#39b7d8", width: 1 } },
    ],
  });
}

onMounted(async () => { await load(); await loadTab(); });
onBeforeUnmount(() => chart?.dispose());
</script>
<template>
  <section class="page-head">
    <div><h2>{{ experiment?.experiment_id || "实验详情" }}</h2><p>510300仅作为沪深300 ETF代理；基准与策略使用同一快照窗口。</p></div>
    <div class="actions">
      <button class="button" @click="replay">重放验证</button>
      <button class="button secondary" @click="archive">归档</button>
    </div>
  </section>
  <p v-if="actionError" class="error">{{ actionError }}</p>
  <div v-if="experiment" class="grid grid-4">
    <article v-for="(value, key) in experiment.metrics" :key="key" class="metric"><label>{{ metricLabel(key) }}</label><strong style="font-size:18px">{{ formatMetricValue(key, value) }}</strong></article>
  </div>
  <div class="spacer" />
  <div class="panel">
    <div class="section-title"><h3>策略净值 vs 510300 ETF代理</h3><span>归一化 · 1.0</span></div>
    <div ref="host" class="chart" />
  </div>
  <div class="spacer" />
  <div v-if="experiment" class="panel">
    <div class="section-title"><h3>复现信息</h3><span>环境锁定</span></div>
    <div class="grid grid-4">
      <article class="metric"><label>引擎版本</label><strong>{{ experiment.engine_version || "未知" }}</strong></article>
      <article class="metric"><label>Git 提交</label><strong>{{ experiment.producer_git_sha || "未知" }}</strong></article>
      <article class="metric"><label>代码哈希</label><strong>{{ (experiment.producer_code_hash || "unknown").slice(0, 24) }}…</strong></article>
      <article class="metric"><label>环境锁定哈希</label><strong>{{ (experiment.environment_lock_sha256 || "unknown").slice(0, 24) }}…</strong></article>
    </div>
    <div v-if="replays.length" class="table-wrap" style="margin-top:16px">
      <table>
        <thead><tr><th>重放时间</th><th>引擎</th><th>结果哈希</th><th>匹配</th></tr></thead>
        <tbody>
          <tr v-for="replay in replays" :key="replay.replay_id">
            <td>{{ replay.ran_at_utc }}</td>
            <td>{{ replay.engine_version }}</td>
            <td>{{ replay.replay_hash.slice(0, 16) }}…</td>
            <td><span :class="['tag', replay.hash_matched ? 'completed' : 'failed']">{{ replay.hash_matched ? "匹配" : "不匹配" }}</span></td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-else style="color:var(--muted);font-size:12px;margin-top:14px">尚无重放记录 — 点击「重放验证」从不可变请求与策略版本重新执行引擎并比对确定性哈希。</p>
    <p v-if="attempts.length" style="color:var(--muted);font-size:12px;margin-top:10px">最近归档尝试：{{ uiLabel(attempts[0].status) }} @ {{ attempts[0].target }}</p>
  </div>
  <div class="spacer" />
  <div class="panel">
    <div class="tabs"><button v-for="name in tabs" :key="name" :class="{ active: tab === name }" @click="tab = name; loadTab()">{{ artifactLabel(name) }}</button></div>
    <div class="table-wrap">
      <table v-if="rows.length">
        <thead><tr><th v-for="(_, key) in rows[0]" :key="key">{{ factLabel(key) }}</th></tr></thead>
        <tbody><tr v-for="(row, index) in rows" :key="index"><td v-for="(value, key) in row" :key="key">{{ value }}</td></tr></tbody>
      </table>
      <div v-else class="empty">当前明细为空</div>
    </div>
  </div>
</template>

<style scoped>
.actions { display: flex; gap: 10px; }
</style>
