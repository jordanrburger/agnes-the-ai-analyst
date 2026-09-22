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
has run): no `Agnes` means a public or guest reader, and every data panel
says "Sign in to see the data".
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


def _page(title: str, subtitle: str, body: str, panels_js: str, before: str = "") -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>{_CSS}</style></head>
<body>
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
    "Finance dashboard",
    "Shared snapshot: every Finance reader sees the same numbers, computed under the "
    "<b>artifacts-demo</b> service account.",
    """
<div class="grid" id="panel-kpis"></div>
<div class="panel"><h2>Revenue by region</h2><div id="panel-revenue_by_region"></div></div>
<div class="panel"><h2>Daily revenue</h2><div id="panel-daily_revenue"></div></div>
""",
    """{
  kpis: function (s, el) {
    var label = {total_revenue: "Total revenue", revenue_last_7d: "Last 7 days", deals: "Deals", avg_deal: "Average deal"};
    el.innerHTML = s.rows.map(function (r) {
      var v = (r[0] === "deals") ? num(r[1]) : money(r[1]);
      return '<div class="card"><div class="k">' + esc(label[r[0]] || r[0]) + '</div><div class="v">' + esc(v) + "</div></div>";
    }).join("");
  },
  revenue_by_region: function (s, el) { bars(el, s.rows.map(function (r) { return r[0]; }), s.rows.map(function (r) { return r[1]; })); },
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
    "Sales rep view",
    "Viewer mode: the queries run as <b>you</b>. The table access policy on demo_sales lets a "
    "rep see only rows where rep_email is their own email.",
    """
<div class="grid" id="panel-my_summary"></div>
<div class="panel"><h2>My revenue by product</h2><div id="panel-my_by_product"></div></div>
<div class="panel"><h2>My latest deals</h2><div id="panel-my_recent"></div></div>
""",
    """{
  my_summary: function (s, el) {
    var r = s.rows[0] || [0, 0, "-", "-"];
    el.innerHTML = '<div class="card"><div class="k">My deals</div><div class="v">' + esc(num(r[0])) + "</div></div>" +
      '<div class="card"><div class="k">My revenue</div><div class="v">' + esc(money(r[1])) + "</div></div>" +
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
    "Q3 market update (public)",
    "A public link: anyone with it can read the text below. The live panel only works for signed-in readers.",
    """
<div class="panel"><h2>Live: revenue by region, as your account sees it</h2><div id="panel-region_totals"></div></div>
""",
    """{
  region_totals: function (s, el) { bars(el, s.rows.map(function (r) { return r[0]; }), s.rows.map(function (r) { return r[1]; })); }
}""",
    before="""
<div class="static"><b>Static summary (baked into the document, safe for anyone):</b>
Q3 closed with growth in every region. Enterprise deals drove most of the increase; Starter
volume stayed flat. This paragraph never changes after publishing - it is plain HTML.</div>
""",
)

ANALYTICS_HTML = (
    """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Team announcement</title>
<style>"""
    + _CSS
    + """</style></head>
<body>
<h1>Team announcement: new pricing goes live on October 1</h1>
<p class="sub">This artifact has <b>readership</b> turned on (reads are recorded, and the reader
menu says so) and a <b>webhook</b> that fires on reads, new versions, comments and proposals.</p>
<div class="panel">
<p>From October 1 the Pro plan includes the reporting add-on at no extra cost. Enterprise
contracts renewing after that date move to the new price book automatically.</p>
<p>Questions: reply in the comments on this page.</p>
</div>
</body></html>
"""
)

GUEST_MARKDOWN = """# Draft: partner onboarding guide

*Status: draft for external review.*

This guide is shared with an outside reviewer through a **guest invitation**. The guest has no
Agnes account: they open a private link, can read this document, comment on any selected
passage, and - because the invitation allows proposals - submit their own edited version.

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

OVERSHARE_MARKDOWN = """# Board pack: preliminary numbers

This artifact runs its live data under the **artifacts-demo** service account, whose
artifact audience is **Finance** and **Leadership** only.

Sharing it with **Sales** would let the service account's numbers reach people the admin never
approved for that account - so Agnes refuses the change with `409 audience_exceeded` instead of
silently narrowing it.
"""
