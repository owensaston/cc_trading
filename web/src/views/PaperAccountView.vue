<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { currentPaperAccount, paperFacts, paperSchedule, reconcilePaperAccount, updatePaperSchedule, type PaperAccount, type PaperFact, type PaperSchedule } from "../api";
import StatusBadge from "../components/StatusBadge.vue";
import { factLabel, formatFactValue } from "../utils/labels";

const account = ref<PaperAccount | null>(null);
const schedule = ref<PaperSchedule | null>(null);
const rows = ref<PaperFact[]>([]);
const latestReconciliation = ref<PaperFact | null>(null);
const loading = ref(true);
const error = ref("");
const actionError = ref("");
const actionMessage = ref("");
const actionBusy = ref<"schedule" | "reconcile" | "" >("");
const route = useRoute();
const section = computed(() => String(route.params.section || "account"));
const title = computed(() => ({ account: "账户概览", positions: "持仓", orders: "订单", fills: "成交", ledger: "账本", reconciliations: "对账" } as Record<string, string>)[section.value] || "账户概览");

async function load() {
  loading.value = true; error.value = ""; actionError.value = "";
  try {
    account.value = await currentPaperAccount();
    schedule.value = await paperSchedule(account.value.account_id);
    const facts = await paperFacts(account.value.account_id, section.value === "account" ? "reconciliations" : section.value as any);
    if (section.value === "account") latestReconciliation.value = facts.items[0] || null;
    else rows.value = facts.items;
  } catch (cause) { error.value = cause instanceof Error ? cause.message : "加载 Paper 账户失败"; }
  finally { loading.value = false; }
}

async function toggleSchedule() {
  if (!schedule.value) return;
  actionBusy.value = "schedule"; actionError.value = ""; actionMessage.value = "";
  try {
    schedule.value = await updatePaperSchedule(schedule.value.account_id, { enabled: !schedule.value.enabled, run_time: schedule.value.run_time, timezone: schedule.value.timezone });
    actionMessage.value = schedule.value.enabled ? "调度已开启；Worker 将按交易日和数据质量门禁生成任务。" : "调度已关闭；后续 Paper 运行需要手动提交。";
  } catch (cause) { actionError.value = cause instanceof Error ? cause.message : "调度更新失败"; }
  finally { actionBusy.value = ""; }
}

async function reconcile() {
  if (!account.value?.current_trade_date) return;
  actionBusy.value = "reconcile"; actionError.value = ""; actionMessage.value = "";
  try {
    latestReconciliation.value = await reconcilePaperAccount(account.value.account_id, account.value.current_trade_date);
    actionMessage.value = latestReconciliation.value.status === "passed" ? "账户对账通过，可以继续下一交易日运行。" : "账户对账未通过，账户已保持阻断状态。";
    await load();
  } catch (cause) { actionError.value = cause instanceof Error ? cause.message : "重新对账失败"; }
  finally { actionBusy.value = ""; }
}
onMounted(load);
watch(() => route.params.section, load);
</script>

<template>
  <main class="page paper-page">
    <header class="page-header"><div><p class="eyebrow">模拟账户</p><h1>Paper 账户中心</h1><p>单一 200,000 元模拟账户；事实、账本与对账均追加写入。</p></div><StatusBadge :value="account?.status || 'loading'" /></header>
    <div v-if="error" class="state-card error-state">{{ error }}</div>
    <div v-else-if="loading" class="state-card">加载账户状态…</div>
    <template v-else-if="account">
      <nav class="section-tabs" aria-label="Paper 账户导航"><RouterLink v-for="item in [{id:'account',label:'概览'},{id:'positions',label:'持仓'},{id:'orders',label:'订单'},{id:'fills',label:'成交'},{id:'ledger',label:'账本'},{id:'reconciliations',label:'对账'}]" :key="item.id" :to="item.id === 'account' ? '/paper' : `/paper/account/${item.id}`">{{ item.label }}</RouterLink></nav>
      <section class="metric-grid"><article><span>账户现金</span><strong>{{ account.cash }}</strong></article><article><span>可用资金</span><strong>{{ account.available_cash }}</strong></article><article><span>当前交易日</span><strong>{{ account.current_trade_date || "尚未运行" }}</strong></article></section>
      <section v-if="section === 'account'" class="panel paper-summary"><div><p class="eyebrow">{{ title }}</p><h2>手动运行优先，调度默认关闭</h2><p>Paper 账户不会产生真实订单；任一对账失败都会停止下一交易日运行。</p><div class="paper-meta"><span>绑定组合：{{ account.portfolio_id || "尚未绑定" }}</span><span>最近对账：{{ latestReconciliation?.status || "尚未对账" }}</span></div></div><div class="paper-actions"><RouterLink class="button secondary" to="/portfolios">去组合中心</RouterLink><button class="button secondary" type="button" :disabled="!account.current_trade_date || !!actionBusy" @click="reconcile">{{ actionBusy === "reconcile" ? "对账中…" : "重新对账" }}</button><button class="button primary" type="button" :disabled="actionBusy !== ''" @click="toggleSchedule">{{ actionBusy === "schedule" ? "保存中…" : (schedule?.enabled ? "关闭调度" : "开启调度") }}</button><small v-if="schedule">{{ schedule.run_time }} · {{ schedule.timezone }}</small></div></section>
      <div v-if="actionMessage" class="state-card success-state" role="status">{{ actionMessage }}</div>
      <div v-if="actionError" class="state-card error-state" role="alert">{{ actionError }}</div>
      <section v-else class="panel"><div class="panel-heading"><div><p class="eyebrow">账户事实</p><h2>{{ title }}</h2></div><span class="muted">{{ rows.length }} 条</span></div><div v-if="!rows.length" class="empty-state">当前没有{{ title }}记录。</div><div v-else class="table-wrap"><table><thead><tr><th v-for="key in Object.keys(rows[0]).slice(0, 8)" :key="key">{{ factLabel(key) }}</th></tr></thead><tbody><tr v-for="row in rows" :key="JSON.stringify(row)"><td v-for="key in Object.keys(rows[0]).slice(0, 8)" :key="key">{{ formatFactValue(key, row[key]) }}</td></tr></tbody></table></div></section>
    </template>
  </main>
</template>
