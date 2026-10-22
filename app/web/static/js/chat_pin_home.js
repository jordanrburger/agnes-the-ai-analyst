// app/web/static/js/chat_pin_home.js
//
// "Pin to Home" on a chat answer whose query returned one number.
//
// Pure functions, no DOM: runnable under plain `node`
// (tests/test_chat_pin_home_js.py). chat.js owns the button and the toast.
//
// The browser only RECOGNISES the case and sends the statement; the server
// runs it again as the signed-in person and refuses anything that is not one
// row with one number, so nothing here is trusted.

const ENVELOPE_PREFIX = /^mcp__.+?__/;

/** The single number in a query result, or null. A result is exactly one row
 *  holding exactly one number; a boolean, a string or a truncated result is
 *  not one. Accepts the MCP `query` result shape ({columns, rows}). */
export function singleNumber(result) {
  if (!result || typeof result !== "object" || !Array.isArray(result.rows) || !Array.isArray(result.columns)) return null;
  if (result.truncated || result.rows.length !== 1 || result.columns.length !== 1) return null;
  const row = result.rows[0];
  const value = Array.isArray(row) ? row[0] : row && typeof row === "object" ? row[result.columns[0]] : undefined;
  if (Array.isArray(row) && row.length !== 1) return null;
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function bashSql(command) {
  if (typeof command !== "string") return "";
  if (/&&|\|\||[;|]/.test(command.replace(/'[^']*'|"(?:\\.|[^"\\])*"/g, ""))) return "";
  const m = /^\s*agnes query\s+(?:"((?:\\.|[^"\\])*)"|'([^']*)')/.exec(command);
  if (!m) return "";
  return m[1] !== undefined ? m[1].replace(/\\(["\\$`])/g, "$1") : m[2];
}

/** The statement a query tool call ran, or "" when this call is not a plain
 *  query we can name (a chained shell command, any other tool). */
export function queryStatement(tool, args) {
  const bare = String(tool || "").replace(ENVELOPE_PREFIX, "");
  if (!args || typeof args !== "object") return "";
  if (bare === "query") return typeof args.sql === "string" ? args.sql.trim() : "";
  if (bare === "Bash") return bashSql(args.command).trim();
  return "";
}

const GENERIC_ALIAS = /^(count|count_star|sum|avg|min|max|total|value|result|n|\?column\?)\W*$/i;

/** A tile name from the column's alias (`total_revenue` becomes "Total
 *  revenue"); a generic or machine-looking alias falls back to the person's
 *  question, trimmed. The server cleans and caps whatever arrives. */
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

/** `{ sql, title }` when a finished tool call is a query that returned one
 *  number, else null. `result` may be a parsed object, a JSON string or an MCP
 *  text envelope; `unwrap` turns any of them into the parsed object. */
export function pinCandidate({ tool, args, result, question, unwrap }) {
  const sql = queryStatement(tool, args);
  if (!sql) return null;
  const parsed = typeof unwrap === "function" ? unwrap(result) : result;
  if (singleNumber(parsed) === null) return null;
  return { sql, title: tileTitle(parsed.columns[0], question) };
}

/** POST the candidate; resolves `{ ok, reused, error }`. */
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
    /* no body */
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

/** What a refusal says. Plain words; no codes. */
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
