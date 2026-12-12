// FinRAG — store.js | Global reactive state + cross-panel coordination
//
// 单一响应式状态源：顶栏徽章 / 侧栏计数 / 面板间跳转 / toast / confirm 全部走这里，
// 替代旧架构的 window._xxx 全局函数 + getElementById 直改 DOM。
import { apiGet } from './api.js';

const { reactive } = Vue;

export const store = reactive({
  panel: 'analyze',           // 当前激活面板：默认进主研判通路（深度分析）
  config: null,               // /api/config 响应
  configError: null,          // config 加载失败信息（健康横幅用）
  kb: {                       // /api/kb/status 镜像（顶栏 + 数据管理 + 概览共用）
    doc_count: 0, meta_count: 0, kb_built: false,
    file_size_kb: 0, analyzed_count: 0, sources: {},
  },
  queryCount: 0,              // 侧栏「智能查询」计数
  verdictDue: 0,              // 侧栏「研判复盘」到期待裁决计数
  verdictReload: 0,           // 自增触发台账重载（新建档 / 裁决后）
  learningReload: 0,          // 自增触发学习历史重载
  chatRequest: null,          // { sessionId, ts } 打开追问会话请求
  toasts: [],                 // { id, msg, type, removing }
  confirm: null,              // { title, message, confirmText, cancelText, danger, resolve }
});

// ── Toast ──

let _toastId = 0;

export function toast(msg, type = 'info', duration = 3500) {
  const t = { id: ++_toastId, msg, type, removing: false };
  store.toasts.push(t);
  if (duration > 0) setTimeout(() => dismissToast(t.id), duration);
}

export function dismissToast(id) {
  const t = store.toasts.find(x => x.id === id);
  if (!t || t.removing) return;
  t.removing = true;
  setTimeout(() => {
    const i = store.toasts.findIndex(x => x.id === id);
    if (i >= 0) store.toasts.splice(i, 1);
  }, 200);
}

// ── Confirm dialog ──

export function confirmDialog(title, message, opts = {}) {
  return new Promise(resolve => {
    store.confirm = {
      title, message,
      confirmText: opts.confirmText || '确认',
      cancelText: opts.cancelText || '取消',
      danger: !!opts.danger,
      resolve,
    };
  });
}

export function resolveConfirm(value) {
  const c = store.confirm;
  store.confirm = null;
  if (c) c.resolve(value);
}

// ── Shared actions ──

export async function refreshKBStatus() {
  try {
    const d = await apiGet('/api/kb/status');
    Object.assign(store.kb, {
      doc_count: d.doc_count || 0,
      meta_count: d.meta_count || 0,
      kb_built: !!d.kb_built,
      file_size_kb: d.file_size_kb || 0,
      analyzed_count: d.analyzed_count || 0,
      sources: d.sources || {},
    });
  } catch (e) { /* silent — 顶栏保持旧值 */ }
}

export function gotoPanel(panel) { store.panel = panel; }

// 跨面板打开追问会话（深度分析结果 / 研判复盘「回看原会话」共用）
export function openChat(sessionId) {
  store.panel = 'analyze';
  store.chatRequest = { sessionId, ts: Date.now() };
}