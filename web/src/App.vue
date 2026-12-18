<script setup lang="ts">
import { computed, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { NConfigProvider, NDialogProvider, NMessageProvider, darkTheme } from "naive-ui";
import Icon from "./components/Icon.vue";
import { useSessionStore } from "./stores/session";

const route = useRoute();
const router = useRouter();
const session = useSessionStore();
const collapsed = ref(localStorage.getItem("quant-sidebar-collapsed") === "true");
const isDark = ref(localStorage.getItem("quant-theme") === "dark");
document.documentElement.classList.toggle("dark", isDark.value);

const groups = [
  { label: "工作台", items: [{ path: "/", label: "指挥中心", icon: "grid" }] },
    { label: "研究", items: [
    { path: "/research/strategies", label: "策略中心 / 策略研究", icon: "code" },
    { path: "/research/backtests/new", label: "回测工作室", icon: "flask" },
    { path: "/research/experiments", label: "实验分析 / 实验管理", icon: "chart" },
    { path: "/market", label: "行情研究", icon: "activity" },
    { path: "/signals", label: "AI 投资决策中心", icon: "chart" },
  ] },
  { label: "组合", items: [{ path: "/portfolios", label: "组合中心", icon: "layers" }] },
  { label: "数据与运行", items: [
    { path: "/data", label: "数据健康", icon: "database" },
    { path: "/tasks", label: "任务中心", icon: "tasks" },
  ] },
];

const pageTitle = computed(() => route.meta.title || "指挥中心");
const isLogin = computed(() => route.path === "/login");
function toggleTheme() { isDark.value = !isDark.value; localStorage.setItem("quant-theme", isDark.value ? "dark" : "light"); document.documentElement.classList.toggle("dark", isDark.value); }
function toggleSidebar() { collapsed.value = !collapsed.value; localStorage.setItem("quant-sidebar-collapsed", String(collapsed.value)); }
async function logout() { await session.logout(); await router.push("/login"); }
function isActive(path: string) { return path === "/" ? route.path === "/" : route.path === path || route.path.startsWith(`${path}/`); }
</script>

<template>
  <n-config-provider :theme="isDark ? darkTheme : null">
    <n-message-provider><n-dialog-provider>
      <div v-if="isLogin" class="auth-page"><router-view /></div>
      <div v-else :class="['app-shell', { collapsed }]">
        <aside class="sidebar" aria-label="主导航">
          <div class="brand"><span class="brand-mark">Q</span><div class="brand-copy"><b>QUANT</b><small>RESEARCH WORKBENCH</small></div></div>
          <div class="workspace-switch"><span class="workspace-dot" /> <span class="brand-copy">Research workspace</span><Icon name="chevron" :size="15" /></div>
          <nav class="main-nav">
            <section v-for="group in groups" :key="group.label" class="nav-group"><p>{{ group.label }}</p><router-link v-for="item in group.items" :key="item.path" :to="item.path" :class="{ active: isActive(item.path) }"><Icon :name="item.icon" :size="17" /><span>{{ item.label }}</span></router-link></section>
          </nav>
          <div class="sidebar-foot"><div class="system-status"><i /> 系统运行正常</div><button class="user-button" @click="logout"><span class="avatar">{{ session.user?.username?.slice(0, 1).toUpperCase() || "U" }}</span><span class="brand-copy"><b>{{ session.user?.username || "研究员" }}</b><small>单用户工作区</small></span><Icon name="logout" :size="16" /></button></div>
        </aside>
        <main class="workspace">
          <header class="topbar"><button class="icon-button sidebar-toggle" :aria-label="collapsed ? '展开导航' : '收起导航'" @click="toggleSidebar"><Icon name="menu" /></button><div class="breadcrumbs"><span>研究工作台</span><b>/</b><strong>{{ pageTitle }}</strong></div><div class="topbar-actions"><span class="environment-chip"><i /> LOCAL / CONTROL PLANE</span><button class="icon-button" aria-label="切换主题" @click="toggleTheme"><Icon :name="isDark ? 'sun' : 'moon'" :size="17" /></button><router-link class="button primary compact" to="/research/backtests/new"><Icon name="plus" :size="16" /> 新建回测</router-link></div></header>
          <div class="mobile-title"><span class="eyebrow">QUANT RESEARCH WORKBENCH</span><h1>{{ pageTitle }}</h1><small class="legacy-product-name">M5 · RESEARCH CONTROL PLANE · A股日频量化工作台 · 系统总览</small></div>
          <router-view />
        </main>
      </div>
    </n-dialog-provider></n-message-provider>
  </n-config-provider>
</template>
