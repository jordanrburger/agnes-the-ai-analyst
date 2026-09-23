"""HTML and Markdown bodies for the demo artifacts.

Every live-data page follows the `artifact-live-data` skill: it reads its
numbers through `Agnes.data(name)`, shows a visible "Data as of ..." line,
and has a Refresh button wired to `Agnes.refresh()`. Charts are inline SVG
drawn by the page's own script — the reader host's CSP forbids any network
script, and no CDN is needed.

Where the helper lives: the reader host appends `<script
src="/_static/agnes-artifact.js" data-token=...>` after the document's last
byte, and only for a reader with a resolved instance identity. So a page
checks for `window.Agnes` on DOMContentLoaded (by then the appended script
has run): no `Agnes` means an anonymous public-link reader, and every data panel
says "Sign in to see the data".

Every page also opens with a "Demo note" box (`demo_note`, light blue):
what the artifact demonstrates, who should open it, what to try. The rest
reads like a real document for its story, so a tester never mistakes an
explanation for an error message.
"""

from __future__ import annotations

_CSS = """
:root { --ink:#1d2433; --muted:#5b6475; --line:#e3e7ee; --accent:#2f6fde; --bg:#f7f9fc; --ok:#1f8a4c; }
* { box-sizing: border-box; }
body { font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; color: var(--ink);
       background: var(--bg); margin: 0; padding: 28px; line-height: 1.45; }
h1 { margin: 0 0 4px; font-size: 26px; } h2 { font-size: 17px; margin: 0 0 10px; }
.sub { color: var(--muted); margin: 0 0 18px; }
.bar { display:flex; gap:12px; align-items:center; background:#fff; border:1px solid var(--line);
       border-radius:10px; padding:10px 14px; margin-bottom:18px; }
.bar #asof { font-weight:600; } .bar #note { color: var(--muted); font-size: 13px; }
button { background: var(--accent); color:#fff; border:0; border-radius:8px; padding:7px 14px; font-size:14px; cursor:pointer; }
button:disabled { background:#aab4c5; cursor:not-allowed; }
.grid { display:grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap:12px; margin-bottom:18px; }
.card { background:#fff; border:1px solid var(--line); border-radius:10px; padding:14px 16px; }
.card .k { color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: .04em; }
.card .v { font-size: 24px; font-weight: 700; margin-top: 4px; }
.panel { background:#fff; border:1px solid var(--line); border-radius:10px; padding:16px; margin-bottom:18px; }
.msg { color: var(--muted); font-style: italic; }
table { border-collapse: collapse; width: 100%; font-size: 14px; }
th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--line); }
th { color: var(--muted); font-weight: 600; } td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
.static { background:#fff; border-left: 4px solid var(--ok); padding: 12px 16px; margin-bottom: 18px; }
.doc { background:#fff; border:1px solid var(--line); border-radius:10px; padding:16px 20px; margin-bottom:18px; }
.doc p { margin: 0 0 10px; } .doc p:last-child { margin-bottom: 0; }
.meta { color: var(--muted); font-size: 13px; margin: 0 0 18px; }
/* The demo note: visibly NOT part of the document, and never styled like an error. */
.demo-note { background:#eef5ff; border:1px solid #c6daf8; border-left:5px solid #2f6fde; border-radius:10px;
             padding:12px 16px; margin: 0 0 22px; font-size:14px; color:#1d2433; }
.demo-note .dn-label { display:inline-block; font-size:11px; font-weight:700; letter-spacing:.06em;
                       text-transform:uppercase; color:#2f6fde; margin-bottom:4px; }
.demo-note p { margin: 4px 0; } .demo-note ul { margin: 4px 0 0 18px; padding: 0; } .demo-note li { margin: 2px 0; }
"""

# The shared runtime every live-data page embeds. PANELS maps a query name
# to a render function taking (snapshot, element). Panels load one after
# another, never in parallel: in `viewer` mode the first read of a query the
# reader has not run yet triggers a refresh, and N parallel panels would ask
# for N refreshes inside one cadence window.
_RUNTIME = r"""
function $(id) { return document.getElementById(id); }
function money(n) { return Number(n).toLocaleString("en-US", {style: "currency", currency: "USD", maximumFractionDigits: 0}); }
function num(n) { return Number(n).toLocaleString("en-US", {maximumFractionDigits: 0}); }
function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]; }); }
function msg(el, text) { el.innerHTML = '<p class="msg">' + esc(text) + "</p>"; }
function table(el, cols, rows, numeric) {
  var h = "<table><thead><tr>" + cols.map(function (c, i) { return '<th class="' + (numeric[i] ? "num" : "") + '">' + esc(c) + "</th>"; }).join("") + "</tr></thead><tbody>";
  rows.forEach(function (r) { h += "<tr>" + r.map(function (v, i) { return '<td class="' + (numeric[i] ? "num" : "") + '">' + esc(numeric[i] ? num(v) : v) + "</td>"; }).join("") + "</tr>"; });
  el.innerHTML = h + "</tbody></table>";
}
function bars(el, labels, values) {
  var max = Math.max.apply(null, values.concat([1])), w = 560, rowH = 34, h = labels.length * rowH + 10;
  var s = '<svg viewBox="0 0 ' + w + " " + h + '" width="100%" role="img" aria-label="bar chart">';
  labels.forEach(function (l, i) {
    var bw = Math.round((values[i] / max) * (w - 230)), y = i * rowH + 6;
    s += '<text x="0" y="' + (y + 18) + '" font-size="14" fill="#1d2433">' + esc(l) + "</text>";
    s += '<rect x="90" y="' + y + '" width="' + bw + '" height="24" rx="4" fill="#2f6fde"></rect>';
    s += '<text x="' + (98 + bw) + '" y="' + (y + 18) + '" font-size="13" fill="#5b6475">' + esc(money(values[i])) + "</text>";
  });
  el.innerHTML = s + "</svg>";
}
function line(el, labels, values) {
  var w = 560, h = 160, pad = 24, max = Math.max.apply(null, values.concat([1])), n = Math.max(values.length - 1, 1);
  var pts = values.map(function (v, i) { return (pad + i * (w - 2 * pad) / n).toFixed(1) + "," + (h - pad - (v / max) * (h - 2 * pad)).toFixed(1); });
  el.innerHTML = '<svg viewBox="0 0 ' + w + " " + h + '" width="100%" role="img" aria-label="line chart">' +
    '<polyline fill="none" stroke="#2f6fde" stroke-width="2.5" points="' + pts.join(" ") + '"></polyline>' +
    '<text x="' + pad + '" y="' + (h - 4) + '" font-size="11" fill="#5b6475">' + esc(labels[0] || "") + "</text>" +
    '<text x="' + (w - pad) + '" y="' + (h - 4) + '" font-size="11" text-anchor="end" fill="#5b6475">' + esc(labels[labels.length - 1] || "") + "</text></svg>";
}

function renderAll() {
  var names = Object.keys(PANELS), newest = null, chain = Promise.resolve();
  names.forEach(function (name) {
    chain = chain.then(function () {
      var el = $("panel-" + name);
      return Agnes.data(name).then(function (snap) {
        if (snap.refreshed_at && (!newest || snap.refreshed_at > newest)) { newest = snap.refreshed_at; }
        if (snap.last_error) { msg(el, "Last refresh failed: " + snap.last_error); return; }
        PANELS[name](snap, el);
      }, function (err) {
        msg(el, err.code === "refresh_required" ? "No data yet - press Refresh." : "Data unavailable (" + (err.code || err.status || err.message) + ").");
      });
    });
  });
  return chain.then(function () {
    var f = Agnes.freshness();
    $("asof").textContent = newest ? "Data as of " + new Date(newest).toLocaleString() : "No data yet - press Refresh";
    $("refresh").disabled = !f.can_refresh;
    $("note").textContent = f.can_refresh ? "" : (f.next_allowed_at ? "Next refresh possible at " + new Date(f.next_allowed_at).toLocaleTimeString() : "");
  });
}

document.addEventListener("DOMContentLoaded", function () {
  if (!window.Agnes) {
    $("asof").textContent = "Live data is shown to signed-in readers only.";
    $("refresh").style.display = "none";
    Object.keys(PANELS).forEach(function (name) { msg($("panel-" + name), "Sign in to see the data."); });
    return;
  }
  // The helper fires onData once its first manifest read succeeds. If that
  // read fails (network, CORS, a dead token) it stays silent, so after a few
  // seconds render anyway and let each panel say what went wrong.
  var fired = false;
  Agnes.onData(function () { fired = true; renderAll(); });
  setTimeout(function () {
    if (fired) { return; }
    renderAll().then(function () {
      if (!fired) { $("asof").textContent = "Live data could not be loaded - see the panels below."; }
    });
  }, 4000);
  $("refresh").addEventListener("click", function () {
    $("note").textContent = "Refreshing...";
    // Resolves once the new snapshot has landed (the helper waits for a
    // `shared` worker job); onData has already redrawn the panels by then.
    Agnes.refresh().then(function (r) {
      return renderAll().then(function () {
        if (r.status === "failed") { $("note").textContent = "Refresh failed: " + (r.error || "unknown error"); }
        else if (r.status === "pending") { $("note").textContent = "Refresh still running - reload in a moment."; }
      });
    }, function (err) { $("note").textContent = "Refresh refused: " + (err.code || err.status); });
  });
});
"""


def demo_note(demonstrates: str, who: str, try_items: list[str]) -> str:
    """The demo-note box: plain words, info style, never phrased as an error.

    Plain HTML with inline styles, so the same box works inside a Markdown
    artifact (the renderer allows raw HTML) as well as in an HTML one.
    """
    items = "".join(f'<li style="margin:2px 0">{t}</li>' for t in try_items)
    return (
        '<div class="demo-note" style="background:#eef5ff;border:1px solid #c6daf8;'
        "border-left:5px solid #2f6fde;border-radius:10px;padding:12px 16px;margin:0 0 22px;"
        'font-size:14px;color:#1d2433;line-height:1.45">'
        '<div class="dn-label" style="font-size:11px;font-weight:700;letter-spacing:.06em;'
        'text-transform:uppercase;color:#2f6fde">Demo note &middot; not part of the document</div>'
        f'<p style="margin:4px 0"><b>What this shows:</b> {demonstrates}</p>'
        f'<p style="margin:4px 0"><b>Who should open it:</b> {who}</p>'
        '<p style="margin:4px 0 0"><b>What to try:</b></p>'
        f'<ul style="margin:4px 0 0 18px;padding:0">{items}</ul>'
        "</div>"
    )


def _page(title: str, subtitle: str, note: str, body: str, panels_js: str, before: str = "") -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>{_CSS}</style></head>
<body>
{note}
<h1>{title}</h1>
<p class="sub">{subtitle}</p>
{before}
<div class="bar"><span id="asof">Loading data...</span><button id="refresh" type="button">Refresh</button><span id="note"></span></div>
{body}
<script>
var PANELS = {panels_js};
{_RUNTIME}
</script>
</body></html>
"""


# KPI cards in a fixed, human order (the query returns them alphabetically).
_KPI_JS = """function (s, el) {
    var order = ["total_revenue", "revenue_last_7d", "deals", "avg_deal"];
    var label = {total_revenue: "Total revenue", revenue_last_7d: "Last 7 days", deals: "Deals closed", avg_deal: "Average deal"};
    var rows = s.rows.slice().sort(function (a, b) { return order.indexOf(a[0]) - order.indexOf(b[0]); });
    el.innerHTML = rows.map(function (r) {
      var v = (r[0] === "deals") ? num(r[1]) : money(r[1]);
      return '<div class="card"><div class="k">' + esc(label[r[0]] || r[0]) + '</div><div class="v">' + esc(v) + "</div></div>";
    }).join("");
  }"""

_BARS_JS = (
    "function (s, el) { bars(el, s.rows.map(function (r) { return r[0]; }), "
    "s.rows.map(function (r) { return r[1]; })); }"
)

FINANCE_QUERIES = [
    {"name": "kpis", "sql": "SELECT metric, value, as_of FROM demo_kpis ORDER BY metric", "max_rows": 20},
    {
        "name": "revenue_by_region",
        "sql": "SELECT region, round(sum(amount), 2) AS revenue FROM demo_sales GROUP BY region ORDER BY revenue DESC",
        "description": "Revenue by region, all time",
        "max_rows": 20,
    },
    {
        "name": "daily_revenue",
        "sql": "SELECT date, round(sum(amount), 2) AS revenue FROM demo_sales GROUP BY date ORDER BY date",
        "max_rows": 400,
    },
]

FINANCE_HTML = _page(
    "Weekly finance review",
    "Sales performance for the Finance and Leadership teams. Prepared by Finance.",
    demo_note(
        "<b>Same data for everyone.</b> The numbers are computed once under the technical account "
        "<b>artifacts-demo</b> and stored, so every reader sees exactly the same figures without "
        "needing access to the raw sales table.",
        "you (admin) and Alice (Finance). Bob and Carol (Sales) are deliberately not shared on it: "
        "for them the link says the artifact does not exist.",
        [
            (
                "Note the EU bar, run <code>simulate.py bump --region EU --pct 15</code>, then press "
                "<b>Refresh</b> here: the EU bar grows and &ldquo;Data as of&rdquo; moves forward."
            ),
            (
                "Press <b>Refresh</b> again at once: it is disabled for a minute "
                "(&ldquo;Next refresh possible at &hellip;&rdquo;)."
            ),
            "Reload the page: same numbers, same time. Reloading reads the stored numbers, it does not re-run the queries.",
        ],
    ),
    """
<div class="grid" id="panel-kpis"></div>
<div class="panel"><h2>Revenue by region</h2><div id="panel-revenue_by_region"></div></div>
<div class="panel"><h2>Daily revenue</h2><div id="panel-daily_revenue"></div></div>
""",
    "{\n  kpis: "
    + _KPI_JS
    + ",\n  revenue_by_region: "
    + _BARS_JS
    + """,
  daily_revenue: function (s, el) { line(el, s.rows.map(function (r) { return r[0]; }), s.rows.map(function (r) { return r[1]; })); }
}""",
)

SALES_QUERIES = [
    {
        "name": "my_summary",
        "sql": "SELECT count(*) AS deals, round(coalesce(sum(amount), 0), 2) AS revenue, "
        "min(date) AS first_deal, max(date) AS last_deal FROM demo_sales",
        "max_rows": 1,
    },
    {
        "name": "my_by_product",
        "sql": "SELECT product, count(*) AS deals, round(sum(amount), 2) AS revenue FROM demo_sales "
        "GROUP BY product ORDER BY revenue DESC",
        "max_rows": 10,
    },
    {
        "name": "my_recent",
        "sql": "SELECT date, rep_email, region, product, amount FROM demo_sales ORDER BY date DESC, amount DESC LIMIT 12",
        "max_rows": 12,
    },
]

SALES_HTML = _page(
    "My sales — last four weeks",
    "Your closed deals, revenue by product and latest wins. One link for the whole sales team.",
    demo_note(
        "<b>Each reader sees their own.</b> The queries run as the person reading. A row policy on "
        "the sales table lets a sales rep see only their own deals; Finance sees every rep.",
        "Bob and Carol (Sales): each sees only their own deals. Alice (Finance) and you (admin) see all reps.",
        [
            (
                "View as Bob, then as Carol: compare the <b>Rep</b> column in &ldquo;Latest deals&rdquo;. "
                "Each sees only their own email."
            ),
            "View as Alice: every rep and region appears.",
            "The first open can say &ldquo;No data yet&rdquo; for a moment, then fills in by itself.",
        ],
    ),
    """
<div class="grid" id="panel-my_summary"></div>
<div class="panel"><h2>Revenue by product</h2><div id="panel-my_by_product"></div></div>
<div class="panel"><h2>Latest deals</h2><div id="panel-my_recent"></div></div>
""",
    """{
  my_summary: function (s, el) {
    var r = s.rows[0] || [0, 0, "-", "-"];
    el.innerHTML = '<div class="card"><div class="k">Deals</div><div class="v">' + esc(num(r[0])) + "</div></div>" +
      '<div class="card"><div class="k">Revenue</div><div class="v">' + esc(money(r[1])) + "</div></div>" +
      '<div class="card"><div class="k">Period</div><div class="v" style="font-size:16px">' + esc(r[2] + " to " + r[3]) + "</div></div>";
  },
  my_by_product: function (s, el) { bars(el, s.rows.map(function (r) { return r[0]; }), s.rows.map(function (r) { return r[2]; })); },
  my_recent: function (s, el) { table(el, ["Date", "Rep", "Region", "Product", "Amount"], s.rows, [false, false, false, false, true]); }
}""",
)

PUBLIC_QUERIES = [
    {
        "name": "region_totals",
        "sql": "SELECT region, round(sum(amount), 2) AS revenue FROM demo_sales GROUP BY region ORDER BY revenue DESC",
        "max_rows": 20,
    },
]

PUBLIC_HTML = _page(
    "Q3 market update",
    "Quarterly note from the Marketing team. Anyone with the link can read it.",
    demo_note(
        "<b>A public link.</b> The text is for anyone, including people without an account. The live "
        "panel shows numbers only to signed-in readers, each with their own access.",
        "an anonymous visitor (a private window), Bob (sees EU only) and Alice (sees every region).",
        [
            (
                "Open the link in a private window without signing in: the text reads, the panel says "
                "&ldquo;Sign in to see the data&rdquo;, and there is no Refresh button."
            ),
            (
                "Set a password (artifact page, <b>&middot;&middot;&middot;</b> menu, <b>Set password</b>) and "
                "open the link in a new private window: you are asked for it. As admin or owner you are never asked."
            ),
        ],
    ),
    """
<div class="panel"><h2>Revenue by region (live, as your account sees it)</h2><div id="panel-region_totals"></div></div>
""",
    "{\n  region_totals: " + _BARS_JS + "\n}",
    before="""
<div class="doc">
<p><b>Summary.</b> Q3 closed with growth in every region. Enterprise deals drove most of the
increase, while Starter volume stayed flat. Average deal size rose for the third quarter in a row.</p>
<p><b>Outlook.</b> We expect Q4 to follow the usual seasonal pattern, with a strong December.
The pricing change announced for October 1 is not yet reflected in these figures.</p>
</div>
""",
)

ANALYTICS_HTML = (
    """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>New pricing goes live on October 1</title>
<style>"""
    + _CSS
    + """</style></head>
<body>
"""
    + demo_note(
        "<b>Who read it, and telling another system.</b> Reader recording is on for this artifact "
        "(the reader menu says so), and the owner can add a webhook that fires on reads, new versions, "
        "and comments.",
        "anyone signed in. Open it as Bob and as Carol, then check <b>Access analytics</b> on the "
        "artifact page as admin.",
        [
            "After Bob and Carol have opened it, the artifact page lists them by name, with the version they read.",
            "On the artifact page, add a webhook with your https://webhook.site address and press <b>Send test</b>.",
        ],
    )
    + """
<h1>New pricing goes live on October 1</h1>
<p class="meta">Announcement from People &amp; Operations &middot; please read by September 30</p>
<div class="doc">
<p>From October 1 the Pro plan includes the reporting add-on at no extra cost. Enterprise
contracts renewing after that date move to the new price book automatically.</p>
<p>What you need to do: nothing for existing Pro customers. For Enterprise renewals, use the new
price book in quotes dated October 1 or later.</p>
<p>Questions: reply in the comments on this page.</p>
</div>
</body></html>
"""
)

REVIEW_MARKDOWN = (
    demo_note(
        "<b>A review with comments.</b> Colleagues comment on a selected passage, or send one "
        "document comment &mdash; often written by their assistant, sometimes the complete suggested "
        "text. Only an Editor publishes versions: the author folds the comments into the next "
        "version and marks each one addressed in it.",
        "everyone signed in reads it; Sales (Bob, Carol) are Commenters. Someone outside Agnes "
        "can only read, through a public link (situation C).",
        [
            "Select a sentence on the review page and add a comment.",
            "Post a document comment; as admin, publish v2 and mark it <b>addressed in v2</b>.",
        ],
    )
    + """

# Partner onboarding guide

*Status: draft for external review.*

## 1. Before the kickoff call

- Sign the mutual NDA.
- Send us the list of people who need access.
- Pick one technical contact on your side.

## 2. First week

1. We create your partner workspace.
2. Your technical contact gets a sandbox login.
3. We run a 60-minute walkthrough together.

## 3. Open questions for the reviewer

- Is the NDA step in the right place, or should it come after the first call?
- Is a 60-minute walkthrough enough?
"""
)

BOARD_QUERIES = [FINANCE_QUERIES[0], FINANCE_QUERIES[1]]

BOARD_HTML = _page(
    "Board pack — preliminary numbers",
    "Prepared by Finance for the board meeting. Confidential: Finance and Leadership only.",
    demo_note(
        "<b>The over-sharing guard.</b> This board pack takes its numbers from the technical account "
        "<b>artifacts-demo</b>, which the admin allowed to serve <b>Finance and Leadership only</b>. "
        "So Agnes will not let anyone share this artifact with Sales or make it public: that would hand "
        "the account's numbers to people it was never approved for. Your own access is fine; the "
        "refusal is the feature being shown.",
        "you (admin) and Alice (Finance) read it normally. The interesting part is on the artifact page.",
        [
            (
                "On the artifact page press <b>Share</b>, tick <b>Sales</b>, press <b>Save</b>: the change is "
                "refused and the sharing stays as it was."
            ),
            (
                "In <b>Settings</b> set &ldquo;Who can open the link&rdquo; to <b>Public</b> and press "
                "<b>Save settings</b>: also refused."
            ),
            (
                "Add Sales to the account's artifact audience (Admin &rarr; Users &rarr; Service accounts, "
                "<b>Set audience</b>) and share again: now it works. Re-run the seed to undo."
            ),
        ],
    ),
    """
<div class="grid" id="panel-kpis"></div>
<div class="panel"><h2>Revenue by region</h2><div id="panel-revenue_by_region"></div></div>
<div class="doc">
<p><b>Commentary.</b> Revenue is tracking ahead of plan, with the largest region contributing the
biggest share of growth. Figures are preliminary until the month-end close and may still move.</p>
</div>
""",
    "{\n  kpis: " + _KPI_JS + ",\n  revenue_by_region: " + _BARS_JS + "\n}",
)
