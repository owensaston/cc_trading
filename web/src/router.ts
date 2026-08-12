import { createRouter, createWebHistory } from "vue-router";
import { useSessionStore } from "./stores/session";

const views: Record<string, () => Promise<any>> = {
  LoginView: () => import("./views/LoginView.vue"), DashboardView: () => import("./views/DashboardView.vue"),
  StrategiesView: () => import("./views/StrategiesView.vue"), StrategyEditorView: () => import("./views/StrategyEditorView.vue"),
  BacktestView: () => import("./views/BacktestView.vue"), ExperimentsView: () => import("./views/ExperimentsView.vue"),
  CompareView: () => import("./views/CompareView.vue"), ExperimentView: () => import("./views/ExperimentView.vue"),
  PortfoliosView: () => import("./views/PortfoliosView.vue"), PortfolioView: () => import("./views/PortfolioView.vue"),
  PortfolioVersionView: () => import("./views/PortfolioVersionView.vue"), PortfolioRunView: () => import("./views/PortfolioRunView.vue"),
  DataView: () => import("./views/DataView.vue"), MarketView: () => import("./views/MarketView.vue"),
  TasksView: () => import("./views/TasksView.vue"), TaskView: () => import("./views/TaskView.vue"),
  PaperAccountView: () => import("./views/PaperAccountView.vue"),
};
const view = (name: string) => views[name];

export const router = createRouter({ history: createWebHistory(), routes: [
  { path: "/login", component: view("LoginView"), meta: { public: true, title: "登录" } },
  { path: "/", component: view("DashboardView"), meta: { title: "指挥中心" } },
  { path: "/research/strategies", component: view("StrategiesView"), meta: { title: "策略中心" } },
  { path: "/research/strategies/:id", component: view("StrategyEditorView"), meta: { title: "策略详情" } },
  { path: "/research/backtests/new", component: view("BacktestView"), meta: { title: "回测工作室" } },
  { path: "/research/experiments", component: view("ExperimentsView"), meta: { title: "实验分析" } },
  { path: "/research/experiments/compare", component: view("CompareView"), meta: { title: "实验对比" } },
  { path: "/research/experiments/:id", component: view("ExperimentView"), meta: { title: "实验详情" } },
  { path: "/portfolios", component: view("PortfoliosView"), meta: { title: "组合中心" } },
  { path: "/portfolios/:id", component: view("PortfolioView"), meta: { title: "组合概览" } },
  { path: "/portfolios/:id/versions/:versionId", component: view("PortfolioVersionView"), meta: { title: "组合版本" } },
  { path: "/portfolios/:id/runs/:runId", component: view("PortfolioRunView"), meta: { title: "组合运行" } },
  { path: "/data", component: view("DataView"), meta: { title: "数据健康" } },
  { path: "/market", component: view("MarketView"), meta: { title: "行情研究" } },
  { path: "/tasks", component: view("TasksView"), meta: { title: "任务中心" } },
  { path: "/tasks/:id", component: view("TaskView"), meta: { title: "任务详情" } },
  { path: "/paper", component: view("PaperAccountView"), meta: { title: "Paper 账户" } },
  { path: "/paper/account", redirect: "/paper" },
  { path: "/paper/account/:section", component: view("PaperAccountView"), meta: { title: "Paper 账户明细" } },
  // M5 compatibility routes.
  { path: "/strategies", redirect: "/research/strategies" },
  { path: "/strategies/:id", redirect: (to) => `/research/strategies/${to.params.id}` },
  { path: "/backtests/new", redirect: "/research/backtests/new" },
  { path: "/experiments", redirect: "/research/experiments" },
  { path: "/experiments/compare", redirect: (to) => ({ path: "/research/experiments/compare", query: to.query }) },
  { path: "/experiments/:id", redirect: (to) => `/research/experiments/${to.params.id}` },
] });

router.beforeEach(async (to) => {
  const session = useSessionStore();
  if (!session.checked) await session.restore();
  if (!to.meta.public && !session.user) return "/login";
  if (to.path === "/login" && session.user) return "/";
  return true;
});
