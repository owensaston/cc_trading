<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api, type Strategy } from "../api";

const items = ref<Strategy[]>([]);
const name = ref("ETF 20/60 均线");
const description = ref("沪深300 ETF 趋势基准策略");
const error = ref("");
const showArchived = ref(false);

async function load() {
  const body = await api<{ items: Strategy[]; total: number }>("/strategies");
  items.value = body.items;
}

async function create() {
  try {
    const row = await api<Strategy>("/strategies", {
      method: "POST",
      body: JSON.stringify({ name: name.value, description: description.value }),
    });
    items.value.unshift(row);
    name.value = "";
    description.value = "";
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : "创建失败";
  }
}

async function setArchived(strategy: Strategy, archived: boolean) {
  try {
    const updated = await api<Strategy>(`/strategies/${strategy.strategy_id}`, {
      method: "PATCH",
      body: JSON.stringify({ archived }),
    });
    const index = items.value.findIndex((item) => item.strategy_id === strategy.strategy_id);
    if (index >= 0) items.value[index] = updated;
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : "操作失败";
  }
}

onMounted(load);
</script>
<template>
  <section class="page-head">
    <div><h2>策略研究</h2><p>受控 Python 源码采用不可变版本，任务始终锁定具体版本。</p></div>
    <label class="filter"><input type="checkbox" v-model="showArchived" /> 显示已归档</label>
  </section>
  <div class="grid grid-2">
    <article class="panel">
      <div class="section-title"><h3>策略目录</h3><span>CONTROLLED ONLY</span></div>
      <div v-for="s in items.filter((item) => showArchived || !item.archived)" :key="s.strategy_id" style="padding:14px 0;border-bottom:1px solid var(--line)">
        <router-link class="link" :to="`/strategies/${s.strategy_id}`">{{ s.name }}</router-link>
        <p style="color:var(--muted);font-size:12px">{{ s.description }}</p>
        <div style="display:flex;gap:8px;align-items:center;margin-top:6px">
          <span :class="['tag', s.archived ? 'failed' : 'completed']">{{ s.archived ? "archived" : "active" }}</span>
          <button v-if="!s.archived" class="button secondary" @click="setArchived(s, true)">归档</button>
          <button v-else class="button secondary" @click="setArchived(s, false)">恢复</button>
        </div>
      </div>
      <div v-if="!items.length" class="empty">创建第一个策略</div>
    </article>
    <form class="panel" @submit.prevent="create">
      <div class="section-title"><h3>新建策略</h3><span>METADATA</span></div>
      <div class="field"><label for="strategy-name">名称</label><input id="strategy-name" v-model="name" /></div>
      <div class="spacer" />
      <div class="field"><label for="strategy-description">说明</label><textarea id="strategy-description" v-model="description" rows="5" /></div>
      <p v-if="error" class="error">{{ error }}</p>
      <div class="spacer" />
      <button class="button">创建并进入编辑器</button>
    </form>
  </div>
</template>

<style scoped>
.filter { display: flex; gap: 8px; align-items: center; color: var(--muted); font-size: 12px; }
</style>
