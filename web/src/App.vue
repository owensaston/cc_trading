<script setup lang="ts">
import { NConfigProvider, NDialogProvider, NMessageProvider, darkTheme } from "naive-ui";
import { useRoute, useRouter } from "vue-router";
import { useSessionStore } from "./stores/session";
const route = useRoute(); const router = useRouter(); const session = useSessionStore();
const nav = [["/", "总览", "⌁"], ["/data", "数据中心", "▦"], ["/market", "行情研究", "⌐"], ["/strategies", "策略研究", "⌘"], ["/backtests/new", "新建回测", "▶"], ["/experiments", "实验管理", "◫"]];
async function logout() { await session.logout(); await router.push("/login"); }
</script>
<template><n-config-provider :theme="darkTheme"><n-message-provider><n-dialog-provider>
  <div v-if="route.path === '/login'" class="auth-page"><router-view /></div>
  <div v-else class="app-shell"><aside class="sidebar"><div class="brand"><span class="brand-mark">Q</span><div><b>QUANT</b><small>RESEARCH OS</small></div></div>
    <nav><router-link v-for="item in nav" :key="item[0]" :to="item[0]"><span>{{ item[2] }}</span>{{ item[1] }}</router-link></nav>
    <div class="sidebar-foot"><div class="pulse"><i /> SYSTEM ONLINE</div><button class="user-button" @click="logout">{{ session.user?.username }} · 退出</button></div></aside>
    <main class="workspace"><header class="workspace-head"><div><p>M5 · RESEARCH CONTROL PLANE</p><h1>A股日频量化工作台</h1></div><span class="market-clock">ASIA / SHANGHAI</span></header><router-view /></main></div>
</n-dialog-provider></n-message-provider></n-config-provider></template>
