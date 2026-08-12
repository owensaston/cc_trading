<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, dataReconciliation, dataReconciliations, snapshotQuality, type DataReconciliation, type SnapshotQuality } from "../api";
import StatusBadge from "../components/StatusBadge.vue";

type Snapshot = { data_snapshot_id: string; status: string; start_date: string; end_date: string };
type Version = { data_version: string; dataset: string; row_count: number; status: string };

const snapshots = ref<Snapshot[]>([]);
const versions = ref<Version[]>([]);
const quality = ref<Record<string, SnapshotQuality>>({});
const reconciliations = ref<DataReconciliation[]>([]);
const selected = ref<DataReconciliation | null>(null);
const loading = ref(true);
const detailLoading = ref(false);
const error = ref("");
const detailError = ref("");
const findingFilter = ref<"all" | "critical" | "warning">("all");
const findingFilters = [
  { id: "all", label: "全部" },
  { id: "critical", label: "关键冲突" },
  { id: "warning", label: "告警" },
] as const;

const filteredFindings = computed(() => {
  const findings = selected.value?.findings || [];
  return findingFilter.value === "all" ? findings : findings.filter((item) => item.severity === findingFilter.value);
});
const selectedSummary = computed(() => {
  if (!selected.value) return "选择一份对账报告查看逐行差异";
  return `${selected.value.compared_row_count} 行 · ${selected.value.critical_conflict_count} 个关键冲突 · ${selected.value.warning_count} 个告警`;
});

async function load() {
  loading.value = true;
  error.value = "";
  try {
    const [snapshotResponse, versionResponse, reconciliationResponse] = await Promise.all([
      api<{ items: Snapshot[] }>("/data/snapshots"),
      api<{ items: Version[] }>("/data/versions"),
      dataReconciliations(),
    ]);
    snapshots.value = snapshotResponse.items;
    versions.value = versionResponse.items;
    reconciliations.value = reconciliationResponse.items;
    await Promise.all(snapshots.value.map(async (snapshot) => {
      try { quality.value[snapshot.data_snapshot_id] = await snapshotQuality(snapshot.data_snapshot_id); } catch { /* legacy snapshots may not have quality metadata */ }
    }));
  } catch (cause) { error.value = cause instanceof Error ? cause.message : "数据健康加载失败"; }
  finally { loading.value = false; }
}

async function openReconciliation(item: DataReconciliation) {
  selected.value = item;
  detailError.value = "";
  detailLoading.value = true;
  try { selected.value = await dataReconciliation(item.reconciliation_id); }
  catch (cause) { detailError.value = cause instanceof Error ? cause.message : "对账详情加载失败"; }
  finally { detailLoading.value = false; }
}

onMounted(load);
</script>

<template>
  <main class="page data-page">
    <section class="page-head"><div><p class="eyebrow">数据质量中心</p><h2>数据健康</h2><p>快照质量、来源对账与 Paper 使用资格；关键冲突会阻断发布和模拟运行。</p></div><RouterLink class="button secondary" to="/paper">查看 Paper 就绪状态</RouterLink></section>
    <div v-if="error" class="state-card error-state" role="alert">{{ error }}</div>
    <div v-else-if="loading" class="state-card">正在读取快照质量与对账报告…</div>
    <template v-else>
      <section class="quality-overview grid grid-4">
        <article class="metric-card"><span class="metric-label">已发布快照</span><strong>{{ snapshots.length }}</strong><small>不可变研究输入</small></article>
        <article class="metric-card"><span class="metric-label">Paper 可用</span><strong class="quality-pass">{{ snapshots.filter((item) => quality[item.data_snapshot_id]?.paper_allowed).length }}</strong><small>通过多源对账门禁</small></article>
        <article class="metric-card"><span class="metric-label">阻断快照</span><strong class="quality-blocked">{{ snapshots.filter((item) => quality[item.data_snapshot_id] && !quality[item.data_snapshot_id].paper_allowed).length }}</strong><small>研究可读，Paper 禁用</small></article>
        <article class="metric-card"><span class="metric-label">对账报告</span><strong>{{ reconciliations.length }}</strong><small>精确十进制规则</small></article>
      </section>
      <div class="spacer" />
    <section class="panel"><div class="section-title"><div><h3>数据快照</h3><p class="panel-note">质量状态来自快照事实；旧快照没有质量元数据时显示“暂无”。</p></div><span>不可变 / 故障即阻断</span></div><div class="table-wrap"><table><thead><tr><th>快照 ID</th><th>覆盖窗口</th><th>质量</th><th>多源对账</th><th>冲突 / 告警</th><th>Paper</th></tr></thead><tbody><tr v-for="snapshot in snapshots" :key="snapshot.data_snapshot_id"><td><code>{{ snapshot.data_snapshot_id }}</code></td><td>{{ snapshot.start_date }} → {{ snapshot.end_date }}</td><td><StatusBadge :value="quality[snapshot.data_snapshot_id]?.quality_status || 'unknown'" /></td><td><StatusBadge :value="quality[snapshot.data_snapshot_id]?.reconciliation_status || 'unknown'" /></td><td>{{ quality[snapshot.data_snapshot_id] ? `${quality[snapshot.data_snapshot_id].critical_conflict_count} / ${quality[snapshot.data_snapshot_id].warning_count}` : "暂无" }}</td><td><span class="tag" :class="quality[snapshot.data_snapshot_id] ? (quality[snapshot.data_snapshot_id].paper_allowed ? 'status-active' : 'status-failed') : ''">{{ quality[snapshot.data_snapshot_id] ? (quality[snapshot.data_snapshot_id].paper_allowed ? "允许" : "阻断") : "暂无" }}</span></td></tr></tbody></table><div v-if="!snapshots.length" class="empty">尚无已发布快照</div></div></section>
      <div class="spacer" />
      <section class="data-quality-split">
        <section class="panel"><div class="section-title"><div><h3>最近多源对账</h3><p class="panel-note">点击报告查看逐证券、逐交易日的差异。</p></div><span>精确十进制</span></div><div class="reconciliation-list"><button v-for="item in reconciliations" :key="item.reconciliation_id" class="reconciliation-row" :class="{ selected: selected?.reconciliation_id === item.reconciliation_id }" type="button" @click="openReconciliation(item)"><span class="reconciliation-main"><b>{{ item.dataset }}</b><small>{{ item.primary_version_id }} ↔ {{ item.secondary_version_id }}</small><small>{{ item.start_date }} → {{ item.end_date }}</small></span><span class="reconciliation-counts"><StatusBadge :value="item.status" /><small>{{ item.critical_conflict_count }} 个关键冲突 · {{ item.warning_count }} 个告警</small></span></button><div v-if="!reconciliations.length" class="empty">尚无多源对账报告</div></div></section>
        <section class="panel detail-panel"><div class="section-title"><div><h3>对账详情</h3><p class="panel-note">{{ selectedSummary }}</p></div><span v-if="selected">{{ selected.rules_version }}</span></div><div v-if="detailError" class="state-card error-state">{{ detailError }}</div><div v-else-if="detailLoading" class="state-card">正在加载逐行差异…</div><div v-else-if="selected" class="detail-content"><dl class="quality-details"><dt>结果哈希</dt><dd><code>{{ selected.result_sha256 }}</code></dd><dt>主源 Manifest</dt><dd><code>{{ selected.primary_manifest_sha256 }}</code></dd><dt>对比源 Manifest</dt><dd><code>{{ selected.secondary_manifest_sha256 }}</code></dd></dl><div class="finding-toolbar"><span>差异明细</span><button v-for="filter in findingFilters" :key="filter.id" type="button" :class="{ active: findingFilter === filter.id }" @click="findingFilter = filter.id">{{ filter.label }}</button></div><div class="finding-list"><article v-for="finding in filteredFindings" :key="finding.finding_id" class="finding" :class="finding.severity"><div class="finding-head"><StatusBadge :value="finding.severity" /><code>{{ finding.row_key }}</code><b>{{ finding.field }}</b></div><p>{{ finding.message }}</p><div class="finding-values"><span>主源：<code>{{ finding.primary_value ?? "null" }}</code></span><span>对比源：<code>{{ finding.secondary_value ?? "null" }}</code></span></div></article><div v-if="!filteredFindings.length" class="empty">当前筛选没有差异</div></div></div><div v-else class="state-box"><strong>尚未选择对账报告</strong><p>选择左侧报告查看关键冲突、告警和版本哈希。</p></div></section>
      </section>
      <div class="spacer" />
      <section class="panel"><div class="section-title"><div><h3>版本清单</h3><p class="panel-note">研究和历史回测可以继续使用旧版本；Paper 只接受质量通过的快照。</p></div><span>Parquet 数据湖</span></div><div class="table-wrap"><table><thead><tr><th>数据集</th><th>版本</th><th>行数</th><th>状态</th></tr></thead><tbody><tr v-for="version in versions" :key="version.data_version"><td>{{ version.dataset }}</td><td><code>{{ version.data_version }}</code></td><td>{{ version.row_count }}</td><td><StatusBadge :value="version.status" /></td></tr></tbody></table></div></section>
    </template>
  </main>
</template>

<style scoped>
.data-page .panel-note { margin: 5px 0 0; color: var(--muted); font-size: 11px; }
.data-page :deep(.status-passed) { color: var(--success); background: #e8f7f0; }
.data-page :deep(.status-blocked), .data-page :deep(.status-critical) { color: var(--danger); background: #fff0f1; }
html.dark .data-page :deep(.status-passed) { background: #143b31; }
html.dark .data-page :deep(.status-blocked), html.dark .data-page :deep(.status-critical) { background: #48252b; }
.quality-pass { color: var(--success) !important; }
.quality-blocked { color: var(--danger) !important; }
.data-quality-split { display: grid; grid-template-columns: minmax(300px, .8fr) minmax(0, 1.2fr); gap: 16px; }
.reconciliation-list { display: grid; gap: 6px; }
.reconciliation-row { display: flex; align-items: center; justify-content: space-between; gap: 14px; width: 100%; padding: 12px; border: 1px solid transparent; border-radius: 8px; background: transparent; color: var(--text); text-align: left; cursor: pointer; transition: background .18s, border-color .18s; }
.reconciliation-row:hover, .reconciliation-row.selected { border-color: var(--line); background: var(--surface-2); }
.reconciliation-main, .reconciliation-counts { display: grid; gap: 4px; min-width: 0; }
.reconciliation-main b { font-size: 12px; }
.reconciliation-main small, .reconciliation-counts small { color: var(--muted); font-size: 10px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.reconciliation-counts { justify-items: end; flex: 0 0 auto; }
.detail-content { display: grid; gap: 16px; }
.quality-details { display: grid; grid-template-columns: 125px minmax(0, 1fr); gap: 10px; margin: 0; font-size: 11px; }
.quality-details dt { color: var(--muted); }
.quality-details dd { margin: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.finding-toolbar { display: flex; align-items: center; gap: 6px; border-top: 1px solid var(--line); padding-top: 14px; color: var(--muted); font-size: 11px; }
.finding-toolbar span { margin-right: auto; color: var(--text); font-weight: 700; }
.finding-toolbar button { border: 1px solid var(--line); border-radius: 6px; padding: 6px 8px; background: var(--surface); color: var(--muted); font-size: 11px; cursor: pointer; }
.finding-toolbar button.active { border-color: var(--primary-2); color: var(--primary-2); background: var(--surface-2); }
.finding-list { display: grid; gap: 8px; max-height: 360px; overflow: auto; }
.finding { padding: 10px; border: 1px solid var(--line); border-left: 3px solid var(--warning); border-radius: 7px; background: var(--surface-2); }
.finding.critical { border-left-color: var(--danger); }
.finding-head { display: flex; align-items: center; gap: 8px; min-width: 0; font-size: 11px; }
.finding-head code { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--muted); }
.finding-head b { margin-left: auto; color: var(--text); }
.finding p { margin: 7px 0; color: var(--muted); font-size: 11px; }
.finding-values { display: grid; gap: 4px; color: var(--muted); font-size: 10px; }
@media (max-width: 900px) { .data-quality-split { grid-template-columns: 1fr; } }
@media (max-width: 520px) { .quality-details { grid-template-columns: 1fr; gap: 4px; } .quality-details dd { margin-bottom: 6px; } .reconciliation-row { align-items: flex-start; flex-direction: column; } .reconciliation-counts { justify-items: start; } .finding-toolbar { flex-wrap: wrap; } .finding-toolbar span { flex-basis: 100%; } }
</style>
