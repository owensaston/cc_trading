<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";

export type PickerInstrument = {
  instrument_id: string; exchange: string; local_code: string;
  name: string; asset_type: string; is_st: boolean;
};

const props = defineProps<{ instruments: PickerInstrument[]; modelValue: string }>();
const emit = defineEmits<{ (event: "update:modelValue", value: string): void }>();

const query = ref("");
const open = ref(false);
const highlight = ref(0);
const input = ref<HTMLElement>();
const list = ref<HTMLElement>();

const selected = computed(() =>
  props.instruments.find((item) => item.instrument_id === props.modelValue)
);

const MAX_VISIBLE = 100;

const filtered = computed(() => {
  const needle = query.value.trim().toLowerCase().replace(/\s+/g, "");
  if (!needle) return props.instruments;
  return props.instruments.filter((item) =>
    `${item.local_code}${item.exchange}${item.name}`.toLowerCase().includes(needle)
  );
});

const visible = computed(() => filtered.value.slice(0, MAX_VISIBLE));
const truncated = computed(() => filtered.value.length > MAX_VISIBLE);

function display(item: PickerInstrument): string {
  const code = `${item.local_code}.${item.exchange}`;
  return item.name && item.name !== code ? `${code} ${item.name}` : code;
}

function select(item: PickerInstrument) {
  emit("update:modelValue", item.instrument_id);
  query.value = display(item);
  open.value = false;
}

function toggle() {
  open.value = !open.value;
  if (open.value) {
    query.value = "";
    highlight.value = 0;
    nextTick(() => input.value?.focus());
  }
}

function onKeydown(event: KeyboardEvent) {
  if (!open.value) {
    if (event.key === "ArrowDown" || event.key === "Enter") {
      open.value = true;
      highlight.value = 0;
      event.preventDefault();
    }
    return;
  }
  if (event.key === "Escape") {
    open.value = false;
  } else if (event.key === "ArrowDown") {
    highlight.value = Math.min(highlight.value + 1, visible.value.length - 1);
    event.preventDefault();
  } else if (event.key === "ArrowUp") {
    highlight.value = Math.max(highlight.value - 1, 0);
    event.preventDefault();
  } else if (event.key === "Enter") {
    const item = visible.value[highlight.value];
    if (item) select(item);
    event.preventDefault();
  }
}

function onBlur() {
  window.setTimeout(() => {
    open.value = false;
    if (selected.value) query.value = display(selected.value);
  }, 120);
}

watch(() => props.modelValue, (value) => {
  const item = props.instruments.find((candidate) => candidate.instrument_id === value);
  if (item) query.value = display(item);
}, { immediate: true });

function scrollIntoView(index: number) {
  const el = list.value?.children[index] as HTMLElement | undefined;
  el?.scrollIntoView({ block: "nearest" });
}

watch(highlight, scrollIntoView);
</script>

<template>
  <div class="picker">
    <input
      ref="input"
      class="picker-input"
      aria-label="证券搜索"
      :value="query"
      :placeholder="selected ? display(selected) : '输入代码 / 名称 / 交易所筛选'"
      @focus="open = true"
      @input="query = ($event.target as HTMLInputElement).value; open = true; highlight = 0"
      @keydown="onKeydown"
      @blur="onBlur"
    />
    <div v-if="open" class="picker-list" ref="list">
      <button
        v-for="(item, index) in visible"
        :key="item.instrument_id"
        type="button"
        :class="['picker-item', { active: index === highlight, chosen: item.instrument_id === modelValue }]"
        @mousedown.prevent="select(item)"
        @mouseenter="highlight = index"
      >
        <span class="code">{{ item.local_code }}.{{ item.exchange }}</span>
        <span class="name">{{ item.name }}</span>
        <i v-if="item.is_st" class="dot st" title="ST" />
      </button>
      <div v-if="!visible.length" class="picker-empty">无匹配证券</div>
      <div v-if="truncated" class="picker-empty">输入关键字缩小范围（共 {{ filtered.length }} 只）</div>
    </div>
  </div>
</template>

<style scoped>
.picker { position: relative; min-width: 220px; }
.picker-input {
  width: 100%; background: var(--surface); border: 1px solid var(--line);
  color: var(--text); padding: 8px 10px; border-radius: 7px;
  color-scheme: light;
}
.picker-list {
  position: absolute; z-index: 20; top: calc(100% + 4px); left: 0; right: 0;
  max-height: 280px; overflow-y: auto; background: var(--surface);
  border: 1px solid var(--line); border-radius: 8px; padding: 5px;
  box-shadow: var(--shadow);
}
.picker-item {
  display: flex; gap: 8px; align-items: center; width: 100%;
  padding: 8px 9px; background: transparent; border: 0; border-radius: 6px;
  color: var(--text); text-align: left; cursor: pointer;
}
.picker-item:hover, .picker-item.active { background: var(--surface-3); }
.picker-item.chosen .code { color: var(--primary-2); }
.code { font: 12px "Fira Code", "Cascadia Code", monospace; color: var(--muted); }
.name { font-size: 12px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-left: auto; }
.dot.st { background: var(--danger); }
.picker-empty { padding: 10px 9px; font-size: 12px; color: var(--muted); }
:global(html.dark) .picker-input { color-scheme: dark; }
</style>
