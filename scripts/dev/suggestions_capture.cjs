// scripts/dev/suggestions_capture.cjs
//
// CommonJS shim used ONCE to capture chat_dashboard.js's suggested-action
// task lists (via a temporary `__TEST_ONLY__` export on that module) into
// tests/fixtures/suggestions/js_output.json — the capture-and-compare
// safety net for the migration that moved the selection to
// app/chat/suggestions.py (spec §5.4 step 3,
// tests/test_chat_suggestions_parity.py).
//
// chat_dashboard.js no longer carries the task arrays or the
// `__TEST_ONLY__` export (deleted the same migration, once the page was
// switched to fetch("/api/chat/suggestions")), so this script can no
// longer run against the current file — it is kept, and the fixture stays
// checked in, as the historical record of what was frozen and how. A
// future change to app/chat/suggestions.py's own task content is verified
// directly against tests/test_chat_suggestions.py, not through this shim.
//
// Original usage (chat_dashboard.js still carrying `__TEST_ONLY__`):
//   node -e 'require("./scripts/dev/suggestions_capture.cjs").captureAll()
//     .then((out) => console.log(JSON.stringify(out, null, 2)))' \
//     > tests/fixtures/suggestions/js_output.json

const path = require("path");
const { pathToFileURL } = require("url");

const CASES = {
  member_with_data: { tables_total: 7, is_admin: false },
  admin_with_data: { tables_total: 7, is_admin: true },
  member_zero: { tables_total: 0, is_admin: false },
  admin_zero: { tables_total: 0, is_admin: true },
};

async function captureAll() {
  const modulePath = path.join(__dirname, "..", "..", "app", "web", "static", "js", "chat_dashboard.js");
  const mod = await import(pathToFileURL(modulePath).href);
  const { ICONS, buildSuggestedActions } = mod.__TEST_ONLY__;
  const iconKeyByMarkup = new Map(Object.entries(ICONS).map(([key, svg]) => [svg, key]));

  const out = {};
  for (const [caseName, capabilities] of Object.entries(CASES)) {
    out[caseName] = buildSuggestedActions(capabilities).map((action) => ({
      id: action.id,
      title: action.title,
      description: action.reason,
      icon_key: iconKeyByMarkup.get(action.icon) ?? null,
      opener: action.task.opener,
    }));
  }
  return out;
}

module.exports = { captureAll };
