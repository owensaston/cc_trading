<script setup lang="ts">
import { onMounted, ref } from "vue"; import { useRouter } from "vue-router"; import { api } from "../api"; import { useSessionStore } from "../stores/session";
const username=ref("admin"),password=ref(""),error=ref(""),initialized=ref(true),busy=ref(false); const session=useSessionStore(),router=useRouter();
onMounted(async()=>{ initialized.value=(await api<{initialized:boolean}>("/auth/setup")).initialized; });
async function submit(){busy.value=true;error.value="";try{await session.login(username.value,password.value);await router.push("/");}catch(e){error.value=e instanceof Error?e.message:"登录失败";}finally{busy.value=false;}}
</script>
<template><form class="login-card" @submit.prevent="submit"><span class="brand-mark">Q</span><h1>研究工作台</h1><p>单用户安全入口 · M4 CONTROL PLANE</p><div v-if="!initialized" class="error">管理员尚未初始化，请先运行 quant-auth bootstrap-admin。</div><div class="field"><label for="login-username">用户名</label><input id="login-username" v-model="username" autocomplete="username" /></div><div class="spacer"/><div class="field"><label for="login-password">密码</label><input id="login-password" v-model="password" type="password" autocomplete="current-password" /></div><p v-if="error" class="error">{{ error }}</p><div class="spacer"/><button class="button" :disabled="busy||!initialized">{{busy?'验证中…':'进入系统'}}</button></form></template>
