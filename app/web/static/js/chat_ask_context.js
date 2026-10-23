const CONTEXT_LINE = /^About the (artifact|agent|table|collection|document|metric) “([^\n]+)” \((artifact|agent|table|collection|document|metric) id: ([^\n)]+)\)\n\n/;

export function splitAskContext(text) {
  const m = CONTEXT_LINE.exec(String(text || ""));
  if (!m || m[1] !== m[3]) return null;
  const question = String(text).slice(m[0].length);
  if (!question.trim()) return null;
  return { context: { kind: m[1], label: m[2], id: m[4].trim() }, question };
}

export function askContextHref(context) {
  const id = encodeURIComponent(context.id);
  if (context.kind === "artifact") return `/artifacts/${id}`;
  if (context.kind === "table") return `/catalog/t/${id}`;
  if (context.kind === "collection") return `/library/${id}`;
  if (context.kind === "metric") return `/metric-catalog/${context.id.split("/").map(encodeURIComponent).join("/")}`;
  if (context.kind === "agent") return `/agents?open=${id}`;
  return "";
}
