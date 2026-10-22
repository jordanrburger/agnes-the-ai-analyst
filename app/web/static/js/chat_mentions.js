const MENTION_RE = /(^|\s)@([^\s@[\]]{0,40})$/;
const KIND_WORD = { table: "Table", artifact: "Artifact", person: "Person" };

export function mentionQuery(text, caret) {
  const before = String(text || "").slice(0, caret);
  const m = MENTION_RE.exec(before);
  if (!m) return null;
  return { start: before.length - m[2].length - 1, needle: m[2] };
}

function safeLabel(label) {
  return String(label || "").replace(/[[\]]/g, (c) => (c === "[" ? "(" : ")")).replace(/\s+/g, " ").trim();
}

export function mentionToken(item) {
  return `@${safeLabel(item.label) || item.id} [${item.kind}:${item.id}]`;
}

export function mentionKindWord(kind) {
  return KIND_WORD[kind] || kind;
}

export function insertMention(text, query, caret, item) {
  const value = String(text || "");
  const token = `${mentionToken(item)} `;
  const next = value.slice(0, query.start) + token + value.slice(caret);
  return { value: next, caret: query.start + token.length };
}

export function rankMentions(items, needle, limit = 8) {
  const q = String(needle || "").toLowerCase();
  const scored = [];
  items.forEach((item, order) => {
    const label = String(item.label || "").toLowerCase();
    const id = String(item.id || "").toLowerCase();
    let score;
    if (!q) score = 2;
    else if (label.startsWith(q) || id.startsWith(q)) score = 0;
    else if (label.split(/[\s_\-/]+/).some((w) => w.startsWith(q))) score = 1;
    else if (label.includes(q) || id.includes(q)) score = 2;
    else return;
    scored.push({ item, score, order });
  });
  scored.sort((a, b) => a.score - b.score || a.order - b.order);
  return scored.slice(0, limit).map((s) => s.item);
}

export function tablesFromCatalog(body) {
  const tables = body && Array.isArray(body.tables) ? body.tables : [];
  const visible = tables.filter((t) => t && typeof t.id === "string" && t.id);
  const ordered = [...visible.filter((t) => t.query_mode !== "internal"), ...visible.filter((t) => t.query_mode === "internal")];
  return ordered.map((t) => ({ kind: "table", id: t.id, label: t.display_name || t.name || t.id }));
}

export function artifactsFromList(body) {
  const rows = body && Array.isArray(body.data) ? body.data : [];
  return rows
    .filter((a) => a && typeof a.id === "string" && a.id)
    .map((a) => ({ kind: "artifact", id: a.id, label: a.title || a.id }));
}

export function peopleFromUsers(body) {
  const rows = Array.isArray(body) ? body : [];
  return rows
    .filter((u) => u && typeof u.email === "string" && u.email && !u.email.endsWith("@system.local"))
    .map((u) => ({ kind: "person", id: u.email, label: u.name || u.email }));
}
