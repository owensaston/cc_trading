import { createRouter, createWebHistory } from "vue-router";
import { useSessionStore } from "./stores/session";

export const router = createRouter({ history: createWebHistory(), routes: [
  { path: "/login", component: () => import("./views/LoginView.vue"), meta: { public: true } },
  { path: "/", component: () => import("./views/DashboardView.vue") },
  { path: "/data", component: () => import("./views/DataView.vue") },
  { path: "/market", component: () => import("./views/MarketView.vue") },
  { path: "/strategies", component: () => import("./views/StrategiesView.vue") },
  { path: "/strategies/:id", component: () => import("./views/StrategyEditorView.vue") },
  { path: "/backtests/new", component: () => import("./views/BacktestView.vue") },
  { path: "/tasks/:id", component: () => import("./views/TaskView.vue") },
  { path: "/experiments", component: () => import("./views/ExperimentsView.vue") },
  { path: "/experiments/compare", component: () => import("./views/CompareView.vue") },
  { path: "/experiments/:id", component: () => import("./views/ExperimentView.vue") },
] });
router.beforeEach(async (to) => { const session = useSessionStore(); if (!session.checked) await session.restore(); if (!to.meta.public && !session.user) return "/login"; if (to.path === "/login" && session.user) return "/"; return true; });
