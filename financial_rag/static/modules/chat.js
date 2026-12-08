// FinRAG — chat.js | 当前会话追问 (Vue)
// 历史会话管理 UI 已精简：会话由分析自动创建，跨面板入口（分析结果/复盘回看）直达当前会话；
// 后端会话档案/追问上下文机制不变。
import { api, apiGet } from './api.js';
import { store, toast } from './store.js';
import { renderMarkdown } from './render.js';

const { ref, watch, nextTick } = Vue;

export const ChatPanel = {
  setup() {
    const currentSid = ref(null);
    const currentTitle = ref('');
    const messages = ref([]);
    const input = ref('');
    const sending = ref(false);
    const msgBox = ref(null);
    const inputEl = ref(null);

    function scrollBottom() {
      nextTick(() => {
        const el = msgBox.value;
        if (el) el.scrollTop = el.scrollHeight;
      });
    }

    async function open(sessionId) {
      currentSid.value = sessionId;
      try {
        const d = await apiGet(`/api/chat/sessions/${sessionId}`);
        messages.value = d.messages || [];
        currentTitle.value = d.title || '';
      } catch (e) {
        console.error('Failed to load chat session:', e);
        toast('会话加载失败：可能已被清理，重新分析即可新建', 'error');
        currentSid.value = null;
        messages.value = [];
      }
      scrollBottom();
      nextTick(() => inputEl.value && inputEl.value.focus());
    }

    // 跨面板打开会话请求（深度分析结果 / 研判复盘回看）
    watch(() => store.chatRequest, (req) => {
      if (req && req.sessionId) open(req.sessionId);
    });

    function close() {
      currentSid.value = null;
      currentTitle.value = '';
      messages.value = [];
    }

    async function sendFollowup() {
      if (!currentSid.value || sending.value) return;
      const sid = currentSid.value; // 在途请求守卫：响应返回时若已切会话则丢弃渲染
      const msg = input.value.trim();
      if (!msg) return;
      input.value = '';
      messages.value.push({ role: 'user', content: msg });
      messages.value.push({ role: 'loading' });
      sending.value = true;
      scrollBottom();
      try {
        const d = await api('/api/chat/followup', { session_id: sid, message: msg });
        if (sid !== currentSid.value) return; // 已切会话：回答属于旧会话，不画进当前视图
        messages.value.pop(); // 移除 loading 占位
        if (d.error) {
          messages.value.push({ role: 'assistant', error: d.error });
          toast(d.error, 'error');
        } else {
          const now = new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
          // 开卷追问质量闭环：回答 + 证据/Guard/检索诊断/组装 trace
          messages.value.push({ role: 'assistant', content: d.answer, quality: d, timestamp: now });
        }
        scrollBottom();
      } catch (e) {
        if (sid !== currentSid.value) return;
        messages.value.pop();
        messages.value.push({ role: 'assistant', error: e.message });
        toast('发送失败: ' + e.message, 'error');
      } finally {
        // 无论是否切会话，输入控件必须恢复可用
        sending.value = false;
        if (sid === currentSid.value) nextTick(() => inputEl.value && inputEl.value.focus());
      }
    }

    const hasMeta = (m) => {
      const meta = m.metadata || {};
      return m.role === 'assistant' && !m.quality && (meta.guard_risk || meta.elapsed_ms || meta.source_count != null);
    };

    return {
      currentSid, currentTitle, messages, input, sending, msgBox, inputEl,
      open, close, sendFollowup, renderMarkdown, hasMeta,
    };
  },
  template: `
  <div v-if="currentSid" class="card" style="padding:0;overflow:hidden">
    <div class="chat-section">
      <div class="chat-main">
        <div class="chat-current-head">
          <span class="chat-current-title">💬 {{ currentTitle || '追问会话' }}</span>
          <button class="chat-close" title="收起追问区（会话档案保留，可从分析结果/复盘页再次打开）" @click="close">收起 ×</button>
        </div>
        <div ref="msgBox" class="chat-messages">
          <div v-if="!messages.length" style="text-align:center;color:var(--text3);padding:40px;font-size:13px">开始追问吧 💬</div>
          <template v-for="(m, i) in messages" :key="i">
            <div v-if="m.role === 'user'" class="chat-msg user">{{ m.content }}</div>
            <div v-else-if="m.role === 'loading'" class="chat-msg loading"><span class="spinner"></span> 分析中...</div>
            <div v-else class="chat-msg assistant">
              <template v-if="m.error"><span style="color:var(--danger)">❌ {{ m.error }}</span></template>
              <template v-else>
                <div v-html="renderMarkdown(m.content)"></div>
                <followup-quality v-if="m.quality" :d="m.quality"></followup-quality>
                <div v-if="hasMeta(m)" class="msg-meta-row">
                  <guard-badge-lite :risk="(m.metadata || {}).guard_risk"></guard-badge-lite>
                  <span v-if="(m.metadata || {}).source_count != null" class="fuq-badge fuq-badge-neutral fuq-badge-sm">📚 {{ m.metadata.source_count }} 来源</span>
                  <span v-if="(m.metadata || {}).elapsed_ms" class="msg-meta-time">⏱ {{ (m.metadata.elapsed_ms / 1000).toFixed(1) }}s</span>
                </div>
                <div v-if="m.timestamp" class="msg-time">{{ m.timestamp }}<template v-if="m.quality && m.quality.elapsed_ms"> · {{ (m.quality.elapsed_ms / 1000).toFixed(1) }}s</template></div>
              </template>
            </div>
          </template>
        </div>
        <div class="chat-input-row">
          <input ref="inputEl" class="input" v-model="input" :disabled="sending" placeholder="追问细节、相关问题、其他角度..." @keydown.enter.exact.prevent="sendFollowup" />
          <button class="btn btn-primary btn-sm" :disabled="sending" @click="sendFollowup">发送</button>
        </div>
      </div>
    </div>
  </div>`,
};