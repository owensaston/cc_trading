<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, type Lifecycle, type Strategy } from "../api";
import StatusBadge from "../components/StatusBadge.vue";
import Icon from "../components/Icon.vue";
import { lifecycleLabel } from "../utils/labels";

const items = ref<Array<Strategy & { lifecycle?: Lifecycle }>>([]);
const name = ref("ETF 20/60 均线");
const description = ref("沪深300 ETF 趋势基准策略");
const error = ref("");
const query = ref("");
const statusFilter = ref("all");
const showArchived = ref(false);
const busy = ref(false);

const filtered = computed(() => items.value.filter((item) => {
  const text = `${item.name} ${item.description}`.toLowerCase();
  const matchesQuery = !query.value || text.includes(query.value.toLowerCase());
  const matchesStatus = statusFilter.value === "all" || item.lifecycle?.status === statusFilter.value;
  return matchesQuery && matchesStatus && (showArchived.value || !item.archived);
}));

async function load() {
  const body = await api<{ items: Strategy[]; total: number }>("/strategies?limit=200");
  items.value = await Promise.all(body.items.map(async (item) => {
    if (!item.current_version_id) return item;
    try { return { ...item, lifecycle: await api<Lifecycle>(`/strategy-versions/${item.current_version_id}/lifecycle`) }; } catch { return item; }
  }));
}
async function create() {
  busy.value = true; error.value = "";
  try { const row = await api<Strategy>("/strategies", { method: "POST", body: JSON.stringify({ name: name.value, description: description.value }) }); items.value.unshift(row); name.value = ""; description.value = ""; } catch (caught) { error.value = caught instanceof Error ? caught.message : "创建失败"; } finally { busy.value = false; }
}
async function setArchived(strategy: Strategy, archived: boolean) {
  try { const updated = await api<Strategy>(`/strategies/${strategy.strategy_id}`, { method: "PATCH", body: JSON.stringify({ archived }) }); const index = items.value.findIndex((item) => item.strategy_id === strategy.strategy_id); if (index >= 0) items.value[index] = { ...items.value[index], ...updated }; } catch (caught) { error.value = caught instanceof Error ? caught.message : "操作失败"; }
}
onMounted(load);
</script>

<template>
  <section class="page-head"><div><span class="eyebrow">研究 / 策略资产</span><h2>策略中心</h2><p>策略族是元数据，策略版本是不可变执行资产；生命周期决定研究与组合准入。受控 Python 源码采用不可变版本。</p></div><router-link class="button" to="/research/backtests/new"><Icon name="plus" :size="16" /> 新建回测</router-link></section>
  <p v-if="error" class="error">{{ error }}</p>
  <div class="toolbar panel"><div class="search-box"><Icon name="search" :size="16" /><input v-model="query" aria-label="搜索策略" placeholder="搜索策略名称或描述" /></div><select v-model="statusFilter" aria-label="生命周期状态"><option value="all">全部状态</option><option v-for="status in ['IDEA','RESEARCH','BACKTEST','VALIDATED','SHADOW','PAPER','DEGRADED','REJECTED','RETIRED']" :key="status" :value="status">{{ lifecycleLabel(status) }}</option></select><label class="check-label"><input v-model="showArchived" type="checkbox" /> 显示已归档</label></div>
  <div class="spacer" /><div class="grid grid-2"><article class="panel strategy-table"><div class="section-title"><div><span class="eyebrow">策略池</span><h3>策略目录</h3></div><span>{{ filtered.length }} / {{ items.length }} 个资产</span></div><div class="table-wrap"><table><thead><tr><th>策略</th><th>生命周期</th><th>当前版本</th><th>更新时间</th><th>操作</th></tr></thead><tbody><tr v-for="strategy in filtered" :key="strategy.strategy_id"><td><router-link class="link strategy-name" :to="`/research/strategies/${strategy.strategy_id}`">{{ strategy.name }}</router-link><small>{{ strategy.description || '暂无描述' }}</small></td><td><StatusBadge :value="strategy.lifecycle?.status || (strategy.current_version_id ? 'RESEARCH' : 'IDEA')" /></td><td><code>{{ strategy.current_version_id ? strategy.current_version_id.slice(0, 12) + '…' : '—' }}</code></td><td>{{ new Date(strategy.updated_at_utc).toLocaleDateString() }}</td><td><button class="button secondary compact" @click="setArchived(strategy, !strategy.archived)">{{ strategy.archived ? '恢复' : '归档' }}</button></td></tr></tbody></table><div v-if="!filtered.length" class="empty">没有匹配的策略资产</div></div></article><form class="panel create-strategy" @submit.prevent="create"><div class="section-title"><div><span class="eyebrow">新建资产</span><h3>创建策略族</h3></div><Icon name="code" :size="20" /></div><p class="muted">先创建策略身份，再在详情页提交第一份受控代码版本。</p><div class="field"><label for="strategy-name">名称</label><input id="strategy-name" v-model="name" required placeholder="例如：质量价值轮动" /></div><div class="field"><label for="strategy-description">研究假设</label><textarea id="strategy-description" v-model="description" rows="5" placeholder="记录策略目标、市场假设和验证范围" /></div><button class="button" :disabled="busy">{{ busy ? '创建中…' : '创建并进入编辑器' }} <Icon name="arrow" :size="15" /></button></form></div>
</template>

<style scoped>
.toolbar{display:flex;align-items:center;gap:12px;padding:12px}.toolbar select{min-height:38px;border:1px solid var(--line);background:var(--surface);color:var(--text);border-radius:7px;padding:8px 10px}.search-box{display:flex;align-items:center;gap:8px;flex:1;color:var(--muted)}.search-box input{width:100%;border:0;background:transparent;color:var(--text);outline:none}.check-label{display:flex;align-items:center;gap:7px;color:var(--muted);font-size:12px;white-space:nowrap}.strategy-name{display:block}.strategy-table td:first-child{min-width:200px}.strategy-table td small{display:block;color:var(--muted);max-width:260px;overflow:hidden;text-overflow:ellipsis;margin-top:3px}.strategy-table code{font-size:10px;color:var(--muted)}.create-strategy{display:grid;align-content:start;gap:16px}.create-strategy .section-title{margin-bottom:0}.create-strategy .button{margin-top:3px;width:100%}
</style>
