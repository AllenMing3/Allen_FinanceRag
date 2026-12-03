// FinRAG — chat.js | Conversation management (Vue)
import { api, apiGet, apiDelete } from './api.js';
import { store, toast, confirmDialog } from './store.js';
import { renderMarkdown } from './render.js';

const { ref, watch, nextTick } = Vue;

export const ChatPanel = {
  setup() {
    const sessions = ref([]);
    const currentSid = ref(null);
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

    async function loadSessions() {
      try {
        const d = await apiGet('/api/chat/sessions');
        sessions.value = d.sessions || [];
      } catch (e) {
        console.error('Failed to load sessions:', e);
      }
    }

    async function open(sessionId) {
      currentSid.value = sessionId;
      try {
        const d = await apiGet(`/api/chat/sessions/${sessionId}`);
        messages.value = d.messages || [];
        loadSessions();
      } catch (e) {
        console.error('Failed to load chat session:', e);
      }
      scrollBottom();
      nextTick(() => inputEl.value && inputEl.value.focus());
    }

    // 跨面板打开会话请求（深度分析结果 / 研判复盘回看）
    watch(() => store.chatRequest, (req) => {
      if (req && req.sessionId) open(req.sessionId);
    });

    async function deleteSession(id) {
      const ok = await confirmDialog('删除会话', '确定删除这个会话？', { danger: true, confirmText: '删除' });
      if (!ok) return;
      try {
        await apiDelete(`/api/chat/sessions/${id}`);
        toast('会话已删除', 'info');
        if (currentSid.value === id) {
          // 自动切到剩余的第一个会话；没有则收起 chat 区
          try {
            const d = await apiGet('/api/chat/sessions');
            const remaining = d.sessions || [];
            if (remaining.length > 0) { open(remaining[0].id); return; }
          } catch (_) { /* silent */ }
          currentSid.value = null;
          messages.value = [];
        }
        loadSessions();
      } catch (e) {
        toast('删除失败: ' + e.message, 'error');
      }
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
      sessions, currentSid, messages, input, sending, msgBox, inputEl,
      open, deleteSession, sendFollowup, loadSessions, renderMarkdown, hasMeta,
    };
  },
  template: `
  <div v-if="currentSid" class="card" style="padding:0;overflow:hidden">
    <div class="chat-section">
      <div class="chat-sidebar">
        <div class="chat-sidebar-header">💬 会话 <button class="btn btn-secondary btn-xs" @click="loadSessions">刷新</button></div>
        <div v-if="!sessions.length" style="text-align:center;color:var(--text3);padding:16px;font-size:11px">尚无会话<br>分析新闻或话题后自动创建</div>
        <div v-for="s in sessions" :key="s.id" class="chat-session-item" :class="{ active: s.id === currentSid }" @click="open(s.id)">
          <span class="chat-session-type" :class="s.type === 'news' ? 'news' : 'topic'">{{ s.type === 'news' ? '新闻' : '话题' }}</span>
          <span class="session-title">{{ s.title }}</span>
          <span class="session-del" @click.stop="deleteSession(s.id)">×</span>
        </div>
      </div>
      <div class="chat-main">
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