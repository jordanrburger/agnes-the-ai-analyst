function bashSql(command) {
  if (typeof command !== "string") return "";
  if (/&&|\|\||[;|]/.test(command.replace(/'[^']*'|"(?:\\.|[^"\\])*"/g, ""))) return "";
  const m = /^\s*agnes query\s+(?:"((?:\\.|[^"\\])*)"|'([^']*)')/.exec(command);
  if (!m) return "";
  return m[1] !== undefined ? m[1].replace(/\\(["\\$`])/g, "$1") : m[2];
}

export function queryStatement(tool, args) {
  const bare = String(tool || "").replace(ENVELOPE_PREFIX, "");
  if (!args || typeof args !== "object") return "";
  if (bare === "query") return typeof args.sql === "string" ? args.sql.trim() : "";
  if (bare === "Bash") return bashSql(args.command).trim();
  return "";
}

const ENVELOPE_PREFIX = /^mcp__.+?__/;
const SQL_STOP_WORDS = new Set(["select", "lateral", "unnest", "values", "only"]);
const WHERE_END = /\b(group\s+by|order\s+by|limit|having|qualify|window|union|intersect|except|offset)\b/i;
const MAX_FILTER_CHARS = 240;
const MAX_DOCUMENTS_PER_SEARCH = 3;

export function bareTool(tool) {
  return String(tool || "").replace(ENVELOPE_PREFIX, "");
}

function parsedResult(result) {
  let value = result;
  if (typeof value === "string") {
    try {
      value = JSON.parse(value);
    } catch (_) {
      return null;
    }
  }
  if (value && typeof value === "object" && Array.isArray(value.content)) {
    const blocks = value.content.filter((b) => b && b.type === "text" && typeof b.text === "string");
    if (!blocks.length) return null;
    try {
      value = JSON.parse(blocks.map((b) => b.text).join("\n"));
    } catch (_) {
      return null;
    }
  }
  return value && typeof value === "object" ? value : null;
}

const blank = (text) => text.replace(/[^\n]/g, " ");

function withoutLiteralsAndComments(sql) {
  return sql
    .replace(/--[^\n]*/g, blank)
    .replace(/\/\*[\s\S]*?\*\//g, blank)
    .replace(/'(?:''|[^'])*'/g, (m) => `'${blank(m.slice(2))}'`)
    .replace(/\b(?:extract|substring|trim|position|overlay)\s*\([^()]*?\bfrom\b/gi, (m) => m.slice(0, -4) + "    ")
    .replace(/\bdistinct\s+from\b/gi, (m) => m.slice(0, -4) + "    ");
}

function cteNames(sql) {
  const names = new Set();
  const re = /(?:\bwith(?:\s+recursive)?|,)\s+("?[A-Za-z_][A-Za-z0-9_]*"?)\s+as\s*(?:not\s+)?(?:materialized\s*)?\(/gi;
  let m;
  while ((m = re.exec(sql))) names.add(m[1].replace(/"/g, "").toLowerCase());
  return names;
}

export function tablesInSql(sql) {
  if (typeof sql !== "string" || !sql.trim()) return [];
  const clean = withoutLiteralsAndComments(sql);
  const ctes = cteNames(clean);
  const found = [];
  const seen = new Set();
  const re = /\b(?:from|join)\s+((?:"[^"]+"|`[^`]+`|[A-Za-z_][A-Za-z0-9_$]*)(?:\s*\.\s*(?:"[^"]+"|`[^`]+`|[A-Za-z_][A-Za-z0-9_$]*))*)(\s*\()?/gi;
  let m;
  while ((m = re.exec(clean))) {
    if (m[2]) continue;
    const segments = m[1].split(/\s*\.\s*/).map((s) => s.replace(/^["`]|["`]$/g, ""));
    const name = segments[segments.length - 1];
    const key = name.toLowerCase();
    if (!name || name.length > 80 || SQL_STOP_WORDS.has(key) || ctes.has(key) || seen.has(key)) continue;
    seen.add(key);
    found.push(name);
  }
  return found;
}

function topLevelWhere(clean) {
  const re = /\bwhere\b/gi;
  let m;
  while ((m = re.exec(clean))) {
    let depth = 0;
    for (let i = 0; i < m.index; i++) {
      if (clean[i] === "(") depth++;
      else if (clean[i] === ")") depth--;
    }
    if (depth === 0) return m.index;
  }
  return -1;
}

export function filtersInSql(sql) {
  if (typeof sql !== "string") return "";
  const clean = withoutLiteralsAndComments(sql);
  const at = topLevelWhere(clean);
  if (at === -1) return "";
  let tail = sql.slice(at + 5);
  const cleanTail = clean.slice(at + 5);
  const end = cleanTail.search(WHERE_END);
  let depth = 0;
  let cut = end === -1 ? cleanTail.length : end;
  for (let i = 0; i < cut; i++) {
    if (cleanTail[i] === "(") depth++;
    else if (cleanTail[i] === ")") {
      depth--;
      if (depth < 0) {
        cut = i;
        break;
      }
    }
  }
  tail = tail.slice(0, cut).replace(/\s+/g, " ").replace(/;\s*$/, "").trim();
  if (tail.length > MAX_FILTER_CHARS) tail = `${tail.slice(0, MAX_FILTER_CHARS - 1).trimEnd()}…`;
  return tail;
}

function rowCount(result) {
  const parsed = parsedResult(result);
  if (!parsed) return null;
  if (Array.isArray(parsed.rows)) return { rows: parsed.rows.length, truncated: parsed.truncated === true };
  if (typeof parsed.rows === "number" && Number.isFinite(parsed.rows)) return { rows: parsed.rows, truncated: false };
  if (typeof parsed.row_count === "number") return { rows: parsed.row_count, truncated: parsed.truncated === true };
  return null;
}

function searchHits(result) {
  const parsed = parsedResult(result);
  const list = parsed && Array.isArray(parsed.results) ? parsed.results : [];
  const hits = [];
  const seen = new Set();
  for (const hit of list) {
    const filename = hit && typeof hit.filename === "string" ? hit.filename.trim() : "";
    if (!filename || seen.has(filename.toLowerCase())) continue;
    seen.add(filename.toLowerCase());
    hits.push({ filename, collectionId: hit.corpus_id || "", fileId: hit.file_id || "" });
  }
  return hits;
}

function metricName(id, result) {
  const parsed = parsedResult(result);
  const display = parsed && (parsed.display_name || parsed.label || parsed.name);
  if (typeof display === "string" && display.trim() && display.trim() !== String(id).split("/").pop()) {
    return display.trim();
  }
  const leaf = String(id).split("/").pop() || String(id);
  const words = leaf.replace(/[_-]+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : String(id);
}

function stringArg(args, key) {
  return args && typeof args[key] === "string" ? args[key].trim() : "";
}

function stepOf(part) {
  const tool = bareTool(part.tool);
  const args = part.args && typeof part.args === "object" ? part.args : {};
  const failed = part.is_error === true || part.state === "output-error";
  const sql = queryStatement(part.tool, args);
  if (sql) {
    const counted = failed ? null : rowCount(part.result);
    return {
      kind: "query",
      sql,
      tables: tablesInSql(sql),
      filters: filtersInSql(sql),
      rows: counted ? counted.rows : null,
      truncated: counted ? counted.truncated : false,
      failed,
    };
  }
  if (tool === "metric_get") {
    const id = stringArg(args, "metric_id");
    return id ? { kind: "metric", id, name: metricName(id, failed ? null : part.result), failed } : null;
  }
  if (tool === "glossary_get") {
    const id = stringArg(args, "term_id");
    return id ? { kind: "glossary", id, failed } : null;
  }
  if (tool === "glossary_search") {
    const query = stringArg(args, "query");
    return query ? { kind: "glossary-search", query, failed } : null;
  }
  if (tool === "collections_search" || tool === "knowledge_search") {
    const query = stringArg(args, "query");
    if (!query) return null;
    const hits = failed ? [] : searchHits(part.result);
    return { kind: "search", query, hits, failed };
  }
  if (tool === "collection_file_read") {
    const fileId = stringArg(args, "file_id");
    const parsed = failed ? null : parsedResult(part.result);
    const filename = parsed && typeof parsed.filename === "string" ? parsed.filename : "";
    return fileId ? { kind: "document", fileId, collectionId: stringArg(args, "collection_id"), filename, failed } : null;
  }
  if (tool === "describe" || tool === "schema" || tool === "get_schema") {
    const id = stringArg(args, "table_id") || stringArg(args, "table");
    return id ? { kind: "table", id, sampled: tool === "describe", failed } : null;
  }
  return null;
}

export function trailSteps(parts) {
  const steps = [];
  for (const part of Array.isArray(parts) ? parts : []) {
    if (!part || (part.type && part.type !== "tool") || !part.tool) continue;
    const step = stepOf(part);
    if (step) steps.push(step);
  }
  return steps;
}

function claimKey(kind, ref) {
  const value = String(ref || "").trim().toLowerCase();
  if (kind === "table") return `table:${value.replace(/"/g, "").split(".").pop()}`;
  if (kind === "document") return `document:${value.split("/").pop()}`;
  return `${kind}:${value}`;
}

export function derivedClaims(steps) {
  const claims = [];
  const seen = new Set();
  const add = (kind, ref, extra) => {
    if (!ref) return;
    const key = claimKey(kind, ref);
    if (seen.has(key)) return;
    seen.add(key);
    claims.push({ kind, ref, verified: true, derived: true, ...extra });
  };
  for (const step of steps) {
    if (step.failed) continue;
    if (step.kind === "query") step.tables.forEach((t) => add("table", t));
    else if (step.kind === "table") add("table", step.id);
    else if (step.kind === "metric") add("metric", step.id);
    else if (step.kind === "glossary") add("glossary", step.id);
    else if (step.kind === "document" && step.filename) add("document", step.filename);
    else if (step.kind === "search") step.hits.slice(0, MAX_DOCUMENTS_PER_SEARCH).forEach((h) => add("document", h.filename));
  }
  return claims;
}

export function mergeClaims(declared, derived) {
  const out = Array.isArray(declared) ? declared.slice() : [];
  const seen = new Set(out.filter((c) => c && c.kind !== "assumption").map((c) => claimKey(c.kind, c.ref)));
  for (const claim of derived) {
    const key = claimKey(claim.kind, claim.ref);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(claim);
  }
  return out;
}

export function rowsLabel(step) {
  if (step.failed) return "Didn't run";
  if (step.rows === null || step.rows === undefined) return "";
  const n = step.rows;
  const word = n === 1 ? "row" : "rows";
  return step.truncated ? `First ${n.toLocaleString("en-US")} ${word} returned` : `${n.toLocaleString("en-US")} ${word} returned`;
}

function listOf(names) {
  if (names.length <= 1) return names.join("");
  if (names.length === 2) return `${names[0]} and ${names[1]}`;
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

export function stepTitle(step) {
  if (step.kind === "query") return step.tables.length ? `Queried ${listOf(step.tables)}` : "Ran a query";
  if (step.kind === "metric") return `Read the ${step.name} definition`;
  if (step.kind === "glossary") return `Read the glossary term ${step.id}`;
  if (step.kind === "glossary-search") return `Checked the glossary for “${step.query}”`;
  if (step.kind === "search") return `Searched documents for “${step.query}”`;
  if (step.kind === "document") return `Read ${step.filename || "a document"}`;
  if (step.kind === "table") return step.sampled ? `Looked at sample rows of ${step.id}` : `Read the columns of ${step.id}`;
  return "";
}

export function singleNumber(result) {
  if (!result || typeof result !== "object" || !Array.isArray(result.rows) || !Array.isArray(result.columns)) return null;
  if (result.truncated || result.rows.length !== 1 || result.columns.length !== 1) return null;
  const row = result.rows[0];
  const value = Array.isArray(row) ? row[0] : row && typeof row === "object" ? row[result.columns[0]] : undefined;
  if (Array.isArray(row) && row.length !== 1) return null;
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

const GENERIC_ALIAS = /^(count|count_star|sum|avg|min|max|total|value|result|n|\?column\?)\W*$/i;

export function tileTitle(column, question) {
  const alias = typeof column === "string" ? column.trim() : "";
  if (/^[A-Za-z][A-Za-z0-9_ ]{1,60}$/.test(alias) && !GENERIC_ALIAS.test(alias)) {
    const words = alias.replace(/_+/g, " ").replace(/\s+/g, " ").trim().toLowerCase();
    return words.charAt(0).toUpperCase() + words.slice(1);
  }
  const asked = typeof question === "string" ? question.replace(/\s+/g, " ").trim() : "";
  if (asked) return asked.length > 70 ? `${asked.slice(0, 69).trimEnd()}…` : asked;
  return "";
}

export function pinCandidate({ tool, args, result, question, unwrap }) {
  const sql = queryStatement(tool, args);
  if (!sql) return null;
  const parsed = typeof unwrap === "function" ? unwrap(result) : result;
  if (singleNumber(parsed) === null) return null;
  return { sql, title: tileTitle(parsed.columns[0], question) };
}

export async function pinToHome(candidate, fetchImpl) {
  const doFetch = fetchImpl || fetch;
  let response;
  try {
    response = await doFetch("/api/me/home/pins/from-query", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({ sql: candidate.sql, title: candidate.title || null }),
    });
  } catch (_e) {
    return { ok: false, error: "network" };
  }
  if (response.ok) return { ok: true, reused: response.status === 200 };
  let error = "";
  try {
    const body = await response.json();
    const detail = body && body.detail;
    error = (detail && (detail.error || detail.code)) || (typeof detail === "string" ? detail : "");
  } catch (_e) {
    return { ok: false, error: `http_${response.status}` };
  }
  return { ok: false, error: error || `http_${response.status}` };
}

export const PIN_COPY = {
  label: "Pin to Home",
  pinned: "Pinned to Home",
  toast: "Pinned to Home",
  open: "Open Home",
  already: "Already on Home",
};

export function pinFailureCopy(error) {
  switch (error) {
    case "pin_limit":
      return "Home is full. Remove a tile there to pin another.";
    case "not_a_single_number":
      return "Only a result of one number can be pinned.";
    case "view_as_read_only":
      return "You can't pin while viewing as someone else.";
    default:
      return "Couldn't pin this to Home. Try again.";
  }
}
