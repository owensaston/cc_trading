<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, type Evaluation, type Portfolio, type Strategy, type Task } from "../api";
import MetricCard from "../components/MetricCard.vue";
import StatusBadge from "../components/StatusBadge.vue";
import Icon from "../components/Icon.vue";

const health = ref<Record<string, any>>({});
const tasks = ref<Task[]>([]);
const strategies = ref<Strategy[]>([]);
const portfolios = ref<Portfolio[]>([]);
const evaluations = ref<Evaluation[]>([]);
const loading = ref(true);
const error = ref("");
const activeTasks = computed(() => tasks.value.filter((task) => !["completed", "failed", "cancelled"].includes(task.status)));
const blockedTasks = computed(() => tasks.value.filter((task) => task.status === "failed" || task.error));
const lifecycleCounts = computed(() => strategies.value.reduce<Record<string, number>>((all, strategy: any) => { const status = strategy.lifecycle?.status || (strategy.current_version_id ? "RESEARCH" : "IDEA"); all[status] = (all[status] || 0) + 1; return all; }, {}));

async function load() {
  loading.value = true; error.value = "";
  try {
    const [system, taskBody, strategyBody, portfolioBody] = await Promise.all([
      api<Record<string, any>>("/system/health"), api<{ items: Task[] }>("/tasks?limit=8"), api<{ items: Strategy[] }>("/strategies?limit=100"), api<{ items: Portfolio[] }>("/portfolios?limit=8"),
    ]);
    health.value = system; tasks.value = taskBody.items; strategies.value = strategyBody.items; portfolios.value = portfolioBody.items;
    evaluations.value = [];
    await Promise.all(strategies.value.filter((strategy: any) => strategy.lifecycle?.latest_evaluation_id).slice(0, 6).map(async (strategy: any) => { try { evaluations.value.push(await api<Evaluation>(`/evaluations/${strategy.lifecycle.latest_evaluation_id}`)); } catch { /* stale lifecycle references remain visible */ } }));
  } catch (caught) { error.value = caught instanceof Error ? caught.message : "总览加载失败"; } finally { loading.value = false; }
}
onMounted(load);
</script>

<template>
  <section class="page-head"><div><span class="eyebrow">COMMAND CENTER / RESEARCH OPERATIONS</span><h2>指挥中心 <small class="inline-label">系统总览</small></h2><p>从研究资产到模拟组合运行的单一工作台。每个状态都有证据，每次运行都可复现。</p></div><div class="page-actions"><router-link class="button secondary" to="/signals"><Icon name="activity" :size="16" /> AI 投资决策</router-link><router-link class="button secondary" to="/research/strategies"><Icon name="code" :size="16" /> 策略中心</router-link><router-link class="button" to="/research/backtests/new"><Icon name="plus" :size="16" /> 新建回测</router-link></div></section>
  <p v-if="error" class="error">{{ error }} <button class="button secondary compact" @click="load">重试</button></p>
  <div v-if="loading" class="panel state-box">正在同步研究工作区…</div>
  <template v-else>
    <div class="grid grid-4"><MetricCard label="研究策略" :value="strategies.length" hint="含版本与生命周期投影" /><MetricCard label="活跃任务" :value="activeTasks.length" hint="持久队列 / SSE 可恢复" tone="positive" /><MetricCard label="组合" :value="portfolios.length" hint="Shadow / Paper 编排" /><MetricCard label="系统状态" :value="health.status === 'ok' ? 'READY' : 'CHECK'" :hint="health.environment || 'Control plane'" :tone="health.status === 'ok' ? 'positive' : 'warning'" /></div>
    <div class="spacer" /><div class="grid grid-2 command-grid"><article class="panel"><div class="section-title"><div><span class="eyebrow">LIFECYCLE MAP</span><h3>策略生命周期</h3></div><router-link class="link" to="/research/strategies">查看全部 →</router-link></div><div class="lifecycle-summary"><div v-for="stage in ['IDEA','RESEARCH','BACKTEST','VALIDATED','SHADOW','PAPER','DEGRADED','REJECTED']" :key="stage" class="lifecycle-count"><span>{{ lifecycleCounts[stage] || 0 }}</span><small>{{ stage }}</small></div></div><div class="next-actions"><div class="section-title"><h3>下一步行动</h3><span>{{ blockedTasks.length }} 条需关注</span></div><router-link v-if="blockedTasks.length" class="action-row danger" :to="`/tasks/${blockedTasks[0].task_id}`"><Icon name="alert" :size="17" /><span><b>处理失败任务</b><small>{{ blockedTasks[0].error?.summary || blockedTasks[0].phase }}</small></span><Icon name="arrow" :size="15" /></router-link><router-link v-else class="action-row" to="/research/strategies"><Icon name="activity" :size="17" /><span><b>继续研究流程</b><small>检查版本、评估和组合准入条件</small></span><Icon name="arrow" :size="15" /></router-link></div></article><article class="panel"><div class="section-title"><div><span class="eyebrow">PORTFOLIO WATCH</span><h3>组合运行状态</h3></div><router-link class="link" to="/portfolios">组合中心 →</router-link></div><div v-for="portfolio in portfolios.slice(0, 4)" :key="portfolio.portfolio_id" class="portfolio-row"><div class="portfolio-icon"><Icon name="layers" :size="17" /></div><div><router-link class="link" :to="`/portfolios/${portfolio.portfolio_id}`">{{ portfolio.name }}</router-link><small>{{ portfolio.current_version ? `v${portfolio.current_version.version_number} · ${portfolio.current_version.members.length} 个策略` : "尚未创建组合版本" }}</small></div><StatusBadge :value="portfolio.status" /></div><div v-if="!portfolios.length" class="state-box compact-state"><strong>还没有组合</strong><p>创建第一个组合，将已验证策略组织成 Shadow/Paper 运行。</p><router-link class="button secondary compact" to="/portfolios">创建组合</router-link></div></article></div>
    <div class="spacer" /><article class="panel"><div class="section-title"><div><span class="eyebrow">LIVE QUEUE</span><h3>最近任务</h3></div><router-link class="link" to="/tasks">任务中心 →</router-link></div><div class="table-wrap"><table><thead><tr><th>任务</th><th>类型</th><th>状态</th><th>阶段</th><th>进度</th><th>创建时间</th></tr></thead><tbody><tr v-for="task in tasks" :key="task.task_id"><td><router-link class="link" :to="`/tasks/${task.task_id}`">{{ task.task_id.slice(0, 12) }}…</router-link></td><td>{{ task.task_type || 'backtest' }}</td><td><StatusBadge :value="task.status" /></td><td>{{ task.phase }}</td><td>{{ task.progress }}%</td><td>{{ new Date(task.created_at_utc).toLocaleString() }}</td></tr></tbody></table><div v-if="!tasks.length" class="empty">暂无任务</div></div></article>
  </template>
</template>

<style scoped>
.page-actions{display:flex;gap:9px}.inline-label{font:400 15px 'Atkinson Hyperlegible',sans-serif;color:var(--muted)}.command-grid{align-items:stretch}.lifecycle-summary{display:grid;grid-template-columns:repeat(4,1fr);gap:9px}.lifecycle-count{padding:12px;background:var(--surface-2);border:1px solid var(--line);border-radius:8px}.lifecycle-count span{display:block;font:600 24px 'Crimson Pro',serif}.lifecycle-count small{color:var(--muted);font:10px 'Fira Code','Cascadia Code',monospace}.next-actions{margin-top:22px}.action-row{display:flex;align-items:center;gap:10px;padding:12px;border:1px solid var(--line);border-radius:8px;color:var(--text);text-decoration:none}.action-row:hover{background:var(--surface-2)}.action-row>svg:last-child{margin-left:auto;color:var(--muted)}.action-row span{display:grid;gap:3px}.action-row small,.portfolio-row small{color:var(--muted);font-size:11px}.action-row.danger{border-color:#f1c2c5;background:#fff9f9;color:var(--danger)}.portfolio-row{display:flex;align-items:center;gap:11px;padding:13px 0;border-bottom:1px solid var(--line)}.portfolio-row:last-child{border:0}.portfolio-row>div:nth-child(2){display:grid;gap:3px;flex:1}.portfolio-icon{display:grid;place-items:center;width:34px;height:34px;border-radius:8px;background:#eaf1ff;color:var(--primary-2)}.compact-state{padding:28px 10px}.legacy-product-name{color:var(--muted);font-size:11px}@media(max-width:600px){.page-actions{width:100%}.page-actions .button{flex:1}.lifecycle-summary{grid-template-columns:repeat(4,1fr)}.lifecycle-count{padding:9px 7px}}
</style>
