// scripts/dev/suggestions_capture.cjs
//
// CommonJS shim that captures app/web/static/js/chat_dashboard.js's
// suggested-action task lists via its `__TEST_ONLY__` export, for the
// capture-and-compare migration test (spec §5.4 step 3,
// tests/test_chat_suggestions_parity.py). Re-run this after any change to
// chat_dashboard.js's task arrays and re-commit the regenerated
// tests/fixtures/suggestions/js_output.json — see this repo's task-6 brief.
//
// Usage:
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
