<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { api, type Task } from "../api";

const route = useRoute();
const task = ref<Task>();
const logs = ref<string[]>([]);
const source = ref<EventSource>();
const lastId = ref(0);
const storageKey = `quant-sse-${route.params.id}`;

async function load() {
  task.value = await api<Task>(`/tasks/${route.params.id}`);
}

function connect() {
  lastId.value = Number(sessionStorage.getItem(storageKey) || 0);
  const url = `/api/v1/tasks/${route.params.id}/events?after=${lastId.value || 0}`;
  source.value = new EventSource(url);
  source.value.onmessage = (event) => {
    lastId.value = Number(event.lastEventId || lastId.value);
    sessionStorage.setItem(storageKey, String(lastId.value));
    logs.value.push(event.data);
    load();
  };
  for (const name of ["task.queued", "task.claimed", "task.running", "runner.started", "runner.completed", "task.completed", "task.failed", "task.cancelled", "strategy.log"]) {
    source.value.addEventListener(name, (event) => {
      const message = event as MessageEvent;
      lastId.value = Number(message.lastEventId || lastId.value);
      sessionStorage.setItem(storageKey, String(lastId.value));
      logs.value.push(message.data);
      load();
      if (["task.completed", "task.failed", "task.cancelled"].includes(name)) source.value?.close();
    });
  }
  source.value.onerror = () => {
    // EventSource 自动重连，并携带浏览器记录的 Last-Event-ID；服务端已支持断点恢复。
  };
}

async function cancel() {
  await api(`/tasks/${route.params.id}/cancel`, { method: "POST" });
  await load();
}

onMounted(async () => { await load(); connect(); });
onBeforeUnmount(() => source.value?.close());
</script>
<template>
  <section class="page-head">
    <div><h2>任务 {{ String(route.params.id).slice(0, 12) }}</h2><p>持久事件流支持 Last-Event-ID 断线恢复，刷新页面不会丢失任务。</p></div>
    <button v-if="task && !['completed', 'failed', 'cancelled'].includes(task.status)" class="button danger" @click="cancel">取消任务</button>
  </section>
  <div class="grid grid-4">
    <article class="metric"><label>STATUS</label><strong style="font-size:18px">{{ task?.status || "loading" }}</strong></article>
    <article class="metric"><label>PHASE</label><strong style="font-size:18px">{{ task?.phase || "—" }}</strong></article>
    <article class="metric"><label>TYPE</label><strong style="font-size:18px">{{ task?.task_type || "backtest" }}</strong></article>
    <article class="metric"><label>RESULT</label><router-link v-if="task?.experiment_id" class="link" :to="`/experiments/${task.experiment_id}`">打开实验 →</router-link><strong v-else style="font-size:15px">PENDING</strong></article>
  </div>
  <div class="spacer" />
  <div class="progress"><i :style="{ width: `${task?.progress || 0}%` }" /></div>
  <div class="spacer" />
  <div class="panel">
    <div class="section-title"><h3>任务事件与策略日志</h3><span>SSE · LAST-EVENT-ID {{ lastId || "0" }}</span></div>
    <div class="terminal">{{ logs.join("\n") || "等待事件…" }}</div>
    <p v-if="task?.error" class="error">{{ task.error.summary }}</p>
  </div>
</template>
