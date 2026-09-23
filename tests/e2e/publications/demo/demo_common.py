"""Shared helpers for the Artifacts demo kit (seed.py, simulate.py).

Talks HTTP to the local Publications compose stack (LOCAL_DEV_MODE=1, so
every main-origin request is the seeded admin `dev@localhost` — no token
needed) and uses `docker compose exec` for the two things the API does not
offer: writing the demo parquet + extract.duckdb into the app container's
DATA_DIR, and minting a PAT for a non-admin demo user (used only to verify
what that user sees; dev mode ignores bearer tokens on the main origin).

Nothing here is shipped: tests/ is excluded from the Docker image.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, NoReturn

import httpx

HERE = Path(__file__).resolve().parent
COMPOSE_FILE = HERE.parent / "docker-compose.yml"
PORT = os.environ.get("AGNES_E2E_PUBLICATIONS_PORT", "8010")
MAIN = os.environ.get("DEMO_MAIN_URL", f"http://localhost:{PORT}")
READER = os.environ.get("DEMO_READER_URL", f"http://hub.localhost:{PORT}")

SOURCE = "demo"  # /data/extracts/demo/
EXTRACT_DIR = f"/data/extracts/{SOURCE}"

# Sales reps in the data. Only bob and carol have accounts; erin and frank
# exist so Finance sees more regions than any single rep does.
REPS = {
    "bob@example.com": "EU",
    "carol@example.com": "NA",
    "erin@example.com": "APAC",
    "frank@example.com": "LATAM",
}


def api() -> httpx.Client:
    return httpx.Client(base_url=MAIN, timeout=60.0, headers={"Accept": "application/json"})


def die(msg: str, resp: httpx.Response | None = None) -> NoReturn:
    if resp is not None:
        msg += f"\n  -> {resp.request.method} {resp.request.url} = {resp.status_code}\n  {resp.text[:1500]}"
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(1)


def expect(resp: httpx.Response, *codes: int) -> Any:
    if resp.status_code not in codes:
        die("unexpected response", resp)
    try:
        return resp.json()
    except ValueError:
        return {}


def compose_exec_python(script: str, *args: str) -> str:
    """Run a Python script inside the app container (stdin), return stdout."""
    cmd = [
        "docker",
        "compose",
        "-f",
        str(COMPOSE_FILE),
        "exec",
        "-T",
        "app",
        "/opt/venv/bin/python",
        "-",
        *args,
    ]
    proc = subprocess.run(cmd, input=script, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        die(f"docker compose exec failed ({proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
    return proc.stdout


# ---------------------------------------------------------------------------
# Demo data inside the container (extract.duckdb contract)
# ---------------------------------------------------------------------------

# Runs INSIDE the app container. argv[1] is the action (reset | bump |
# new-day), argv[2] a JSON of options. Writes
#   /data/extracts/demo/data/demo_sales.parquet
#   /data/extracts/demo/data/demo_kpis.parquet
#   /data/extracts/demo/extract.duckdb  (_meta + one view per table)
# Parquets are written to a temp name and renamed, so a concurrent reader
# never sees a half-written file.
_CONTAINER_DATA_SCRIPT = r'''
import json, os, random, sys
from datetime import date, datetime, timedelta, timezone
import duckdb

action = sys.argv[1]
opts = json.loads(sys.argv[2])
root = "/data/extracts/demo"
data = f"{root}/data"
os.makedirs(data, exist_ok=True)
sales_pq = f"{data}/demo_sales.parquet"
kpis_pq = f"{data}/demo_kpis.parquet"
reps = opts["reps"]
products = [("Starter", 400), ("Pro", 1500), ("Enterprise", 6000)]

def day_rows(day, rng):
    rows = []
    for rep, region in reps.items():
        for _ in range(rng.randint(1, 3)):
            product, base = rng.choice(products)
            amount = round(base * rng.uniform(0.7, 1.3), 2)
            rows.append((day, region, rep, product, amount))
    return rows

con = duckdb.connect()
con.execute("CREATE TABLE sales (date DATE, region VARCHAR, rep_email VARCHAR, product VARCHAR, amount DOUBLE)")
if action == "reset" or not os.path.exists(sales_pq):
    rng = random.Random(42)
    end = date(2026, 9, 21)
    rows = []
    for i in range(27, -1, -1):
        rows += day_rows(end - timedelta(days=i), rng)
    con.executemany("INSERT INTO sales VALUES (?, ?, ?, ?, ?)", rows)
else:
    con.execute(f"INSERT INTO sales SELECT * FROM read_parquet('{sales_pq}')")

if action == "bump":
    factor = 1 + float(opts["pct"]) / 100.0
    region = opts.get("region")
    if region:
        con.execute("UPDATE sales SET amount = round(amount * ?, 2) WHERE region = ?", [factor, region])
    else:
        con.execute("UPDATE sales SET amount = round(amount * ?, 2)", [factor])
elif action == "new-day":
    last = con.execute("SELECT max(date) FROM sales").fetchone()[0]
    nxt = last + timedelta(days=1)
    rng = random.Random(nxt.toordinal())
    con.executemany("INSERT INTO sales VALUES (?, ?, ?, ?, ?)", day_rows(nxt, rng))

con.execute("""CREATE TABLE kpis AS
  SELECT 'total_revenue' AS metric, round(sum(amount), 2) AS value, max(date) AS as_of FROM sales
  UNION ALL SELECT 'deals', count(*)::DOUBLE, max(date) FROM sales
  UNION ALL SELECT 'avg_deal', round(avg(amount), 2), max(date) FROM sales
  UNION ALL SELECT 'revenue_last_7d', round(sum(amount) FILTER (WHERE date > (SELECT max(date) FROM sales) - 7), 2), max(date) FROM sales
""")

for table, path in (("sales", sales_pq), ("kpis", kpis_pq)):
    tmp = path + ".tmp"
    con.execute(f"COPY (SELECT * FROM {table} ORDER BY ALL) TO '{tmp}' (FORMAT PARQUET)")
    os.replace(tmp, path)

db_tmp = f"{root}/extract.duckdb.tmp"
if os.path.exists(db_tmp):
    os.remove(db_tmp)
ex = duckdb.connect(db_tmp)
ex.execute("""CREATE TABLE _meta (table_name VARCHAR NOT NULL, description VARCHAR, rows BIGINT,
  size_bytes BIGINT, extracted_at TIMESTAMP, query_mode VARCHAR DEFAULT 'local')""")
now = datetime.now(timezone.utc).replace(tzinfo=None)
for name, path, desc in (
    ("demo_sales", sales_pq, "Demo: one row per closed deal (date, region, rep_email, product, amount)"),
    ("demo_kpis", kpis_pq, "Demo: headline KPIs derived from demo_sales (metric, value, as_of)"),
):
    ex.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{path}')")
    n = ex.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
    ex.execute("INSERT INTO _meta VALUES (?, ?, ?, ?, ?, 'local')", [name, desc, n, os.path.getsize(path), now])
ex.close()
os.replace(db_tmp, f"{root}/extract.duckdb")

summary = con.execute("""SELECT region, round(sum(amount), 2) FROM sales GROUP BY 1 ORDER BY 1""").fetchall()
total = con.execute("SELECT round(sum(amount), 2), count(*), max(date) FROM sales").fetchone()
print(json.dumps({"by_region": {r: v for r, v in summary}, "total": total[0], "rows": total[1], "as_of": str(total[2])}))
'''


def write_demo_data(action: str, **opts) -> dict:
    opts["reps"] = REPS
    out = compose_exec_python(_CONTAINER_DATA_SCRIPT, action, json.dumps(opts))
    return json.loads(out.strip().splitlines()[-1])


def trigger_rebuild(client: httpx.Client, wait_for_table: str = "demo_sales", timeout_s: int = 90) -> None:
    """Enqueue the data-refresh job scoped to `local` rows (the Keboola
    extractor is skipped; the orchestrator re-ATTACHes every extract.duckdb)
    and wait until the table answers a catalog query."""
    expect(client.post("/api/sync/trigger", params={"source": "local"}), 200, 202)
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = client.post("/api/query", json={"sql": f"SELECT count(*) AS n FROM {wait_for_table}"})
        if last.status_code == 200:
            return
        time.sleep(2)
    die(f"{wait_for_table} did not become queryable after the rebuild", last)


def mint_user_pat(email: str, name: str = "demo-kit") -> str:
    """Mint a PAT for a demo user through the app's own PAT pipeline.

    Dev-only shortcut: the API only mints PATs for the CALLER (dev@localhost
    in LOCAL_DEV_MODE) or for a service account. The token is printed for
    the operator's shell and never written to disk.
    """
    script = r"""
import sys
from app.api.tokens import mint_pat, CreateTokenRequest
from src.repositories import users_repo
u = users_repo().get_by_email_ci(sys.argv[1])
if not u:
    raise SystemExit("no such user: " + sys.argv[1])
res = mint_pat(u["id"], u["email"], CreateTokenRequest(name=sys.argv[2], expires_in_days=7))
print(res.token)
"""
    return compose_exec_python(script, email, name).strip().splitlines()[-1]


def mint_service_account_pat(client: httpx.Client, sa_id: str, name: str = "demo-kit") -> str:
    """Mint a 7-day PAT for a service account through the admin API (the
    supported path: an admin mints tokens FOR a service account). Kept in
    memory only."""
    body = expect(
        client.post(f"/api/admin/service-accounts/{sa_id}/tokens", json={"name": name, "expires_in_days": 7}),
        200,
        201,
    )
    return body["token"]


def reader_as(pat: str) -> httpx.Client:
    """A client on the reader host that authenticates as the PAT's owner
    (`Authorization: Bearer`, which the reader host accepts for reads,
    comments and comment status changes)."""
    return httpx.Client(
        base_url=READER,
        timeout=60.0,
        headers={"Accept": "application/json", "Authorization": f"Bearer {pat}"},
    )
