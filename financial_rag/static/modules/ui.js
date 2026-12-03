// FinRAG — ui.js | Shared UI components (Vue)
//
// 折叠卡片 / 折叠分区 / 空状态 / 加载指示 / Toast / Confirm。
// 折叠状态沿用 localStorage 'finrag-collapse'，与旧版用户习惯兼容。
import { store, dismissToast, resolveConfirm } from './store.js';

const { ref, computed } = Vue;

// ── 折叠状态持久化 ──

const _CK = 'finrag-collapse';
const _saved = (() => { try { return JSON.parse(localStorage.getItem(_CK) || '{}'); } catch { return {}; } })();
function _persist() { try { localStorage.setItem(_CK, JSON.stringify(_saved)); } catch { /* ignore */ } }

export function useCollapse(key, defaultCollapsed = false) {
  const collapsed = ref(_saved[key] ?? defaultCollapsed);
  const toggle = (e) => {
    if (e && e.target.closest('button, .btn, input, select, a')) return;
    collapsed.value = !collapsed.value;
    _saved[key] = collapsed.value;
    _persist();
  };
  return { collapsed, toggle };
}

// ── 折叠卡片 ──
// header 插槽存在时渲染 .card-header（标题 + 右侧按钮），否则渲染 h3。
// tag 插槽用于标题右侧的小标签。

export const CollapseCard = {
  props: {
    title: String, icon: String, cid: String,
    defaultCollapsed: Boolean, cardStyle: Object,
  },
  setup(props) {
    const key = computed(() => props.cid || ('card-' + (props.title || '').trim().substring(0, 30)));
    const { collapsed, toggle } = useCollapse(key.value, props.defaultCollapsed);
    return { collapsed, toggle };
  },
  template: `
  <div class="card" data-collapsible :class="{ 'card-collapsed': collapsed }" :style="cardStyle">
    <div v-if="$slots.header" class="card-header" @click="toggle">
      <slot name="header"></slot>
      <span class="collapse-icon">▾</span>
    </div>
    <h3 v-else @click="toggle">
      <span v-if="icon" class="card-icon">{{ icon }}</span> {{ title }}
      <slot name="tag"></slot>
      <span class="collapse-icon">▾</span>
    </h3>
    <div class="card-body"><slot></slot></div>
  </div>`,
};

// ── 折叠分区（section divider + 内容）──

export const CollapseSection = {
  props: {
    title: String, icon: String, desc: String,
    collapsible: Boolean, defaultCollapsed: Boolean,
  },
  setup(props) {
    const key = 'sec-' + (props.title || '').trim();
    const { collapsed, toggle } = useCollapse(key, props.defaultCollapsed);
    return { collapsed, toggle };
  },
  template: `
  <div>
    <div class="section-divider" :data-collapsible="collapsible || null"
         :class="{ 'section-collapsed': collapsible && collapsed }"
         @click="collapsible && toggle($event)">
      <span class="sd-icon">{{ icon }}</span>
      <span class="sd-title">{{ title }}</span>
      <span class="sd-desc">{{ desc }}</span>
      <span v-if="collapsible" class="collapse-icon">▾</span>
    </div>
    <div v-show="!collapsible || !collapsed"><slot></slot></div>
  </div>`,
};

// ── 空状态 / 加载 ──

export const EmptyState = {
  props: { icon: String, text: String, hint: String, compact: Boolean },
  template: `
  <div class="empty-state" :style="compact ? { padding: '16px' } : null">
    <div class="icon">{{ icon }}</div>
    <p>{{ text }}</p>
    <div v-if="hint" class="hint">{{ hint }}</div>
  </div>`,
};

export const LoadingBox = {
  props: { show: Boolean, text: String },
  template: `
  <div class="loading" :class="{ show }">
    <div class="spinner"></div>
    <p>{{ text }}</p>
  </div>`,
};

export const ProgressBar = {
  props: { pct: Number, cls: String },
  setup(props) {
    const width = computed(() => Math.min(100, Math.max(0, props.pct || 0)));
    return { width };
  },
  template: `
  <div class="progress-bar">
    <div class="progress-fill" :class="cls" :style="{ width: width + '%' }"></div>
  </div>`,
};

// ── Toast host ──

const TOAST_ICONS = { success: '✓', error: '✗', warning: '⚠', info: 'ℹ' };

export const ToastHost = {
  setup() {
    return { store, dismissToast, TOAST_ICONS };
  },
  template: `
  <div class="toast-container">
    <div v-for="t in store.toasts" :key="t.id" class="toast" :class="[t.type, { removing: t.removing }]">
      <span class="toast-icon">{{ TOAST_ICONS[t.type] || 'ℹ' }}</span>
      <span class="toast-msg">{{ t.msg }}</span>
      <span class="toast-close" @click="dismissToast(t.id)">✕</span>
    </div>
  </div>`,
};

// ── Confirm host ──

export const ConfirmHost = {
  setup() {
    return { store, resolveConfirm };
  },
  template: `
  <div v-if="store.confirm" class="modal-overlay" @click.self="resolveConfirm(false)">
    <div class="modal-box">
      <h3>{{ store.confirm.title }}</h3>
      <p>{{ store.confirm.message }}</p>
      <div class="modal-actions">
        <button class="btn btn-secondary" @click="resolveConfirm(false)">{{ store.confirm.cancelText }}</button>
        <button class="btn" :class="store.confirm.danger ? 'btn-danger' : 'btn-primary'" @click="resolveConfirm(true)">{{ store.confirm.confirmText }}</button>
      </div>
    </div>
  </div>`,
};