<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { api, archiveKey, idempotent, replayKey, type Experiment } from "../api";
import { formatMetricValue, uiLabel } from "../utils/labels";

const router = useRouter();
const items = ref<Experiment[]>([]);
const total = ref(0);
const limit = 20;
const offset = ref(0);
const selected = ref<string[]>([]);
const error = ref("");

async function load() {
  const body = await api<{ items: Experiment[]; total: number }>(
    `/experiments?limit=${limit}&offset=${offset.value}`
  );
  items.value = body.items;
  total.value = body.total;
}

function toggle(experimentId: string) {
  const index = selected.value.indexOf(experimentId);
  if (index >= 0) selected.value.splice(index, 1);
  else if (selected.value.length < 6) selected.value.push(experimentId);
}

function compare() {
  if (selected.value.length >= 2) {
    router.push({ path: "/experiments/compare", query: { ids: selected.value.join(",") } });
  }
}

async function replay(experimentId: string) {
  error.value = "";
  try {
    const task = await idempotent<{ task_id: string; status: string; reused: boolean }>(
      `/experiments/${experimentId}/replay`, replayKey(experimentId)
    );
    await router.push(`/tasks/${task.task_id}`);
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : "重放失败";
  }
}

async function archive(experimentId: string) {
  error.value = "";
  try {
    await idempotent<{ task_id: string; status: string }>(
      `/experiments/${experimentId}/archive`, archiveKey(experimentId)
    );
    await load();
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : "归档失败";
  }
}

onMounted(load);
</script>
<template>
  <section class="page-head">
    <div><h2>实验管理</h2><p>确定性哈希、不可变产物与策略/数据快照引用；可重放验证与归档。</p></div>
    <button class="button" :disabled="selected.length < 2" @click="compare">对比所选实验 ({{ selected.length }})</button>
  </section>
  <p v-if="error" class="error">{{ error }}</p>
  <div class="panel table-wrap">
    <table>
      <thead>
        <tr><th></th><th>实验</th><th>累计收益</th><th>最大回撤</th><th>Sharpe</th><th>确定性哈希</th><th>操作</th></tr>
      </thead>
      <tbody>
        <tr v-for="e in items" :key="e.experiment_id" :class="{ selected: selected.includes(e.experiment_id) }">
          <td><input type="checkbox" :checked="selected.includes(e.experiment_id)" @change="toggle(e.experiment_id)" /></td>
          <td><router-link class="link" :to="`/experiments/${e.experiment_id}`">{{ e.experiment_id }}</router-link></td>
          <td :class="Number(e.metrics.cumulative_return) >= 0 ? 'up' : 'down'">{{ formatMetricValue("cumulative_return", e.metrics.cumulative_return) }}</td>
          <td class="down">{{ formatMetricValue("maximum_drawdown", e.metrics.maximum_drawdown) }}</td>
          <td>{{ formatMetricValue("sharpe", e.metrics.sharpe) }}</td>
          <td>{{ e.deterministic_result_hash.slice(0, 16) }}…</td>
          <td>
            <button class="button secondary" @click="replay(e.experiment_id)">重放</button>
            <span v-if="e.archive" :class="['tag', e.archive.status === 'archived' ? 'completed' : 'failed']" style="margin-left:6px">{{ uiLabel(e.archive.status) }}</span>
            <button v-else class="button secondary" style="margin-left:6px" @click="archive(e.experiment_id)">归档</button>
          </td>
        </tr>
      </tbody>
    </table>
    <div v-if="!items.length" class="empty">尚无完成的实验</div>
    <div v-if="total > limit" class="pagination">
      <button class="button secondary" :disabled="offset === 0" @click="offset -= limit; load()">上一页</button>
      <span>{{ offset + 1 }}–{{ Math.min(offset + limit, total) }} / {{ total }}</span>
      <button class="button secondary" :disabled="offset + limit >= total" @click="offset += limit; load()">下一页</button>
    </div>
  </div>
</template>

<style scoped>
.selected { background: #101d26; }
.pagination { display: flex; gap: 14px; align-items: center; justify-content: flex-end; padding: 14px 4px; color: var(--muted); font-size: 12px; }
</style>
