<script setup lang="ts">
const modules = ["数据中心", "策略研究", "回测任务", "实验管理", "模拟交易"];
</script>

<template>
  <main class="shell">
    <header class="topbar">
      <div>
        <p class="eyebrow">QUANT SYSTEM · MILESTONE 1</p>
        <h1>A股日频量化工作台</h1>
      </div>
      <span class="status"><i /> 工程骨架就绪</span>
    </header>

    <section class="panel" aria-labelledby="foundation-title">
      <div>
        <p class="eyebrow">FOUNDATION</p>
        <h2 id="foundation-title">模块化单体 · 独立任务进程</h2>
        <p class="description">
          当前页面只验证 Vue、TypeScript 和深色设计基线。数据、回测与交易功能将在后续里程碑逐步接入。
        </p>
      </div>
      <ul>
        <li v-for="module in modules" :key="module">{{ module }}</li>
      </ul>
    </section>
  </main>
</template>
