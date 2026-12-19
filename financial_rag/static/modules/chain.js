// FinRAG — chain.js | 事件链共享工具（graph.js / verdict.js 同口径）
//
// 并查集成组 + 成员关系读取（正向 chain 优先，反向 chain_links 兜底）。
// 链级合成数学在服务端 verdict.synthesize_chain（唯一口径），这里只负责分组与关系读取，
// 两个前端不再各写一套并查集 / 关系兜底，避免口径漂移。

export function chainComponents(entries) {
  const es = entries || [];
  const idx = new Map(es.map((e, i) => [e.id, i]));
  const parent = es.map((_, i) => i);
  const find = (i) => { while (parent[i] !== i) { parent[i] = parent[parent[i]]; i = parent[i]; } return i; };
  const union = (a, b) => { const ra = find(a), rb = find(b); if (ra !== rb) parent[rb] = ra; };
  for (let i = 0; i < es.length; i++) {
    const rid = ((es[i].chain || {}).related_verdict_id);
    if (rid && idx.has(rid)) union(i, idx.get(rid));
    for (const l of (es[i].chain_links || [])) if (l && idx.has(l.id)) union(i, idx.get(l.id));
  }
  const byRoot = new Map();
  es.forEach((e, i) => { const r = find(i); if (!byRoot.has(r)) byRoot.set(r, []); byRoot.get(r).push(e); });
  return [...byRoot.values()];
}

// 成员相对前情的关系：先读自身 chain，反向从组内 chain_links 读回（不冤枉成「独立」）
export function relationOf(members, m) {
  const c = (m && m.chain) || {};
  let rel = c.relation, reason = c.reason || '', relatedId = c.related_verdict_id || '';
  if (!rel) {
    for (const p of (members || [])) {
      const l = (p.chain_links || []).find((x) => x && x.id === m.id);
      if (l) { rel = l.relation; reason = l.reason || ''; relatedId = p.id; break; }
    }
  }
  return { rel: rel || 'independent', reason, relatedId };
}
