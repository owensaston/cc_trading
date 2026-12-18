<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api } from "../api";
import Icon from "../components/Icon.vue";
import StatusBadge from "../components/StatusBadge.vue";

type Snapshot = {
  data_snapshot_id: string;
  status: string;
  start_date: string;
  end_date: string;
  created_at_utc?: string;
  members?: Array<{ dataset: string; data_version: string }>;
  survivorship_bias_status?: string;
  warnings?: string[];
};

const snapshots = ref<Snapshot[]>([]);
const selectedId = ref("");
const loading = ref(true);
const error = ref("");
const checkedAt = ref("");
const selected = computed(() => snapshots.value.find((item) => item.data_snapshot_id === selectedId.value));
const missingDatasets = computed(() => {
  const present = new Set((selected.value?.members || []).map((item) => item.dataset));
  return [
    { key: "corporate_actions", label: "现金分红事件及公告日期" },
    { key: "financial_statements", label: "财务快照及公告日期" },
    { key: "industry_classifications", label: "历史行业归属" },
    { key: "historical_st_status", label: "历史 ST 状态" },
  ].filter((item) => !present.has(item.key));
});
const canEmitSignal = computed(() => Boolean(selected.value && selected.value.status === "published" && missingDatasets.value.length === 0 && selected.value.survivorship_bias_status === "resolved"));

async function load() {
  loading.value = true;
  error.value = "";
  try {
    const result = await api<{ items: Snapshot[] }>("/data/snapshots");
    snapshots.value = result.items || [];
    if (!snapshots.value.some((item) => item.data_snapshot_id === selectedId.value)) {
      selectedId.value = snapshots.value[0]?.data_snapshot_id || "";
    }
    checkedAt.value = new Date().toLocaleString();
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : "无法读取数据快照";
  } finally {
    loading.value = false;
  }
}
onMounted(load);
</script>

<template>
  <section class="page-head">
    <div>
      <span class="eyebrow">SELF-SUSTAINING / DAILY DECISION DESK</span>
      <h2>AI 投资决策中心 <small class="inline-label">每日信号</small></h2>
      <p>只展示由已发布数据快照和已验证策略生成的信号。数据不完整时明确阻断，不用模拟数据填充。</p>
    </div>
    <div class="page-actions">
      <button class="button secondary" :disabled="loading" @click="load"><Icon name="refresh" :size="15" /> 刷新数据</button>
      <router-link class="button secondary" to="/market">行情研究</router-link>
    </div>
  </section>

  <p v-if="error" class="error">{{ error }}</p>
  <div v-if="loading" class="panel state-box">正在检查最新数据快照…</div>
  <template v-else>
    <section class="panel status-panel">
      <div class="status-head">
        <div>
          <span class="eyebrow">SIGNAL GATE</span>
          <h3>{{ canEmitSignal ? "数据门禁通过" : "当前没有可执行信号" }}</h3>
          <p>{{ canEmitSignal ? "数据快照满足基础准入条件；仍需完成策略评估和 Shadow 验证。" : "策略不会因月度收益目标而强制交易。当前数据条件不足，买入/卖出信号保持关闭。" }}</p>
        </div>
        <span :class="['gate-pill', canEmitSignal ? 'ready' : 'blocked']">{{ canEmitSignal ? "READY FOR VALIDATION" : "BLOCKED / NO TRADE" }}</span>
      </div>
      <div class="gate-grid">
        <div><small>可用快照</small><strong>{{ snapshots.length }}</strong></div>
        <div><small>选中快照状态</small><strong>{{ selected?.status || "N/A" }}</strong></div>
        <div><small>缺失数据集</small><strong>{{ missingDatasets.length }}</strong></div>
        <div><small>最近检查</small><strong>{{ checkedAt || "—" }}</strong></div>
      </div>
    </section>

    <section class="panel">
      <div class="section-title"><div><span class="eyebrow">DATA SNAPSHOT</span><h3>决策数据源</h3></div><StatusBadge :value="selected?.status || 'unavailable'" /></div>
      <div v-if="!snapshots.length" class="empty">当前没有已发布的数据快照。请先在「数据健康」完成行情数据采集和快照发布。</div>
      <template v-else>
        <div class="field snapshot-field">
          <label for="signal-snapshot">选择不可变数据快照</label>
          <select id="signal-snapshot" v-model="selectedId">
            <option v-for="snapshot in snapshots" :key="snapshot.data_snapshot_id" :value="snapshot.data_snapshot_id">
              {{ snapshot.data_snapshot_id }} · {{ snapshot.start_date }} 至 {{ snapshot.end_date }}
            </option>
          </select>
        </div>
        <div v-if="selected" class="snapshot-meta">
          <span>覆盖区间：{{ selected.start_date }} — {{ selected.end_date }}</span>
          <span>幸存者偏差：{{ selected.survivorship_bias_status || "未确认" }}</span>
          <span>数据集：{{ selected.members?.length || 0 }}</span>
        </div>
      </template>
    </section>

    <section class="panel">
      <div class="section-title"><div><span class="eyebrow">PRE-TRADE CHECKLIST</span><h3>信号生成前置条件</h3></div><span class="muted">{{ missingDatasets.length }} 项待补齐</span></div>
      <div v-for="item in missingDatasets" :key="item.key" class="check-row">
        <span class="check-icon blocked-icon"><Icon name="alert" :size="15" /></span>
        <div><b>{{ item.label }}</b><small>当前快照未包含该数据集，不能证明历史决策时点数据可用。</small></div>
        <span class="check-state">缺失</span>
      </div>
      <div v-if="selected?.survivorship_bias_status !== 'resolved'" class="check-row">
        <span class="check-icon blocked-icon"><Icon name="alert" :size="15" /></span>
        <div><b>历史股票池 / 幸存者偏差审计</b><small>快照未标记为已解决，禁止据此宣称历史策略有效。</small></div>
        <span class="check-state">未通过</span>
      </div>
      <div v-if="!selected" class="empty">选择快照后显示具体阻断项。</div>
    </section>

    <section class="panel signal-placeholder">
      <span class="eyebrow">TODAY'S RECOMMENDATION</span>
      <h3>观望 · NO TRADE</h3>
      <p>这不是策略计算得出的卖出或买入信号，而是数据门禁未通过时的安全状态。当前不会生成虚构标的、价格或目标仓位。</p>
      <div class="disclaimer">真实信号需要：完整 Point-in-Time 数据 → 因子计算 → 策略评估 PASS → Shadow 验证 → 人工批准进入 Paper。</div>
    </section>
  </template>
</template>

<style scoped>
.inline-label{font:400 14px sans-serif;color:var(--muted)}.page-actions{display:flex;gap:8px}.status-panel{border-left:3px solid var(--danger)}.status-head{display:flex;justify-content:space-between;gap:18px;align-items:flex-start}.status-head h3{font-size:20px;margin:7px 0}.status-head p,.signal-placeholder p{color:var(--muted);font-size:12px;line-height:1.7;max-width:720px}.gate-pill{font:11px monospace;padding:7px 10px;border-radius:5px;white-space:nowrap}.gate-pill.blocked{color:#b45309;background:#fff7e6;border:1px solid #f3d49b}.gate-pill.ready{color:#15803d;background:#effcf3;border:1px solid #b6e4c2}.gate-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:18px}.gate-grid>div{background:var(--surface-2);padding:12px;border-radius:7px;display:grid;gap:7px}.gate-grid small,.snapshot-meta,.check-row small{color:var(--muted);font-size:11px}.gate-grid strong{font:600 16px monospace}.snapshot-field{max-width:600px;display:grid;gap:7px}.snapshot-field label{font-size:11px;color:var(--muted)}.snapshot-field select{padding:9px;border:1px solid var(--line);border-radius:7px;background:var(--surface);color:var(--text)}.snapshot-meta{display:flex;gap:18px;flex-wrap:wrap;margin-top:14px}.check-row{display:flex;align-items:center;gap:12px;padding:12px 0;border-bottom:1px solid var(--line)}.check-row:last-child{border:0}.check-row>div{display:grid;gap:4px;flex:1}.check-row b{font-size:12px}.check-icon{width:28px;height:28px;border-radius:7px;display:grid;place-items:center}.blocked-icon{background:#fff2e7;color:#c2410c}.check-state{font-size:11px;color:#c2410c}.signal-placeholder{border-left:3px solid #d97706}.signal-placeholder h3{font-size:22px;margin:8px 0}.disclaimer{margin-top:12px;padding:10px;background:var(--surface-2);border-radius:6px;color:var(--muted);font-size:11px;line-height:1.7}.muted{font-size:11px;color:var(--muted)}@media(max-width:650px){.gate-grid{grid-template-columns:repeat(2,1fr)}.status-head{display:grid}.page-actions{width:100%}}
</style>
