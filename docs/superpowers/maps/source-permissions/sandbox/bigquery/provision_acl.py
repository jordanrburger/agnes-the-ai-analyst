import json
import os
import subprocess
import tempfile
import urllib.error
import urllib.request

P = os.environ["PROJECT"]
ME = os.environ["ME"]
L = "us-central1"
D = f"{P}.iam.gserviceaccount.com"
TOK = subprocess.check_output(["gcloud", "auth", "print-access-token", f"--account={ME}"]).decode().strip()


def call(method: str, url: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        url,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {TOK}", "Content-Type": "application/json", "x-goog-user-project": P},
    )
    try:
        return json.load(urllib.request.urlopen(req))
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {url}: {e.code} {e.read().decode()[:300]}") from e


def sa(n: str) -> str:
    return f"serviceAccount:agnes-t-{n}@{D}"


def bq(*args: str) -> str:
    return subprocess.check_output(["bq", f"--project_id={P}", *args]).decode()


def bq_sql(sql: str) -> None:
    subprocess.check_call(
        ["bq", f"--project_id={P}", f"--location={L}", "query", "--use_legacy_sql=false", "--format=none", sql]
    )


dc = f"https://datacatalog.googleapis.com/v1/projects/{P}/locations/{L}"
tax = call(
    "POST",
    f"{dc}/taxonomies",
    {"displayName": "agnes_acl_test", "activatedPolicyTypes": ["FINE_GRAINED_ACCESS_CONTROL"]},
)
tags = {
    n: call("POST", f"https://datacatalog.googleapis.com/v1/{tax['name']}/policyTags", {"displayName": n})["name"]
    for n in ("PII", "Finance")
}
readers = {"PII": ["hr", "shared"], "Finance": ["finance", "hr", "shared"]}
for n, who in readers.items():
    call(
        "POST",
        f"https://datacatalog.googleapis.com/v1/{tags[n]}:setIamPolicy",
        {
            "policy": {
                "bindings": [{"role": "roles/datacatalog.categoryFineGrainedReader", "members": [sa(w) for w in who]}]
            }
        },
    )

dp = f"https://bigquerydatapolicy.googleapis.com/v1/projects/{P}/locations/{L}/dataPolicies"
for tag, rule, pid in (("PII", "SHA256", "mask_pii_sha"), ("Finance", "DEFAULT_MASKING_VALUE", "mask_fin_default")):
    d = call(
        "POST",
        dp,
        {
            "dataPolicyId": pid,
            "dataPolicyType": "DATA_MASKING_POLICY",
            "policyTag": tags[tag],
            "dataMaskingPolicy": {"predefinedExpression": rule},
        },
    )
    call(
        "POST",
        f"https://bigquerydatapolicy.googleapis.com/v1/{d['name']}:setIamPolicy",
        {"policy": {"bindings": [{"role": "roles/bigquerydatapolicy.maskedReader", "members": [sa("analyst")]}]}},
    )

for tbl, cols in (
    ("src_hr.employees", {"salary": "Finance", "ssn": "PII"}),
    ("src_sales.orders", {"customer_email": "PII"}),
):
    schema = json.loads(bq("show", "--schema", "--format=json", f"{P}:{tbl}"))
    for f in schema:
        if f["name"] in cols:
            f["policyTags"] = {"names": [tags[cols[f["name"]]]]}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump(schema, fh)
    bq("update", f"{P}:{tbl}", fh.name)

g = lambda *ns: ", ".join(f"'{sa(n)}'" for n in ns)
bq_sql(f"""
CREATE OR REPLACE ROW ACCESS POLICY rap_hr_all ON src_hr.employees GRANT TO ({g("hr", "shared")}) FILTER USING (TRUE);
CREATE OR REPLACE ROW ACCESS POLICY rap_self ON src_hr.employees GRANT TO ({g("analyst", "none")}) FILTER USING (email = SESSION_USER());
CREATE OR REPLACE ROW ACCESS POLICY rap_finance ON src_hr.employees GRANT TO ({g("finance")}) FILTER USING (department = 'Finance');
CREATE OR REPLACE ROW ACCESS POLICY rap_orders_all ON src_sales.orders GRANT TO ({g("finance", "hr", "shared")}) FILTER USING (TRUE);
CREATE OR REPLACE ROW ACCESS POLICY rap_orders_eu ON src_sales.orders GRANT TO ({g("analyst")}) FILTER USING (region = 'EU');
""")

bq_sql(f"""
CREATE OR REPLACE VIEW dv_general.v_employees AS SELECT id,name,email,department,salary,ssn FROM `{P}.src_hr.employees`;
CREATE OR REPLACE VIEW dv_general.v_orders AS SELECT order_id,region,amount,customer_email FROM `{P}.src_sales.orders`;
CREATE OR REPLACE VIEW dv_restricted.v_audit_log AS SELECT * FROM `{P}.src_audit.audit_log`;
CREATE OR REPLACE VIEW dv_mixed.v_orders_mixed AS SELECT order_id,region,amount FROM `{P}.src_sales.orders`;
CREATE OR REPLACE VIEW dv_mixed.v_salaries AS SELECT id,name,salary FROM `{P}.src_hr.employees`;
""")


def add_acl(ds: str, entries: list[dict]) -> None:
    d = json.loads(bq("show", "--format=json", f"{P}:{ds}"))
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump({"access": d["access"] + entries}, fh)
    bq("update", "--source", fh.name, f"{P}:{ds}")


reader = lambda n: {"role": "READER", "userByEmail": f"agnes-t-{n}@{D}"}
authorized = lambda ds: {"dataset": {"dataset": {"projectId": P, "datasetId": ds}, "targetTypes": ["VIEWS"]}}
add_acl("dv_general", [reader(n) for n in ("analyst", "hr", "finance", "none", "shared")])
add_acl("dv_restricted", [reader(n) for n in ("hr", "shared")])
for src in ("src_hr", "src_sales", "src_audit"):
    add_acl(src, [authorized(v) for v in ("dv_general", "dv_restricted", "dv_mixed")])

for view, who in (
    ("dv_mixed.v_orders_mixed", ("analyst", "finance", "shared")),
    ("dv_mixed.v_salaries", ("finance", "shared")),
):
    for n in who:
        bq("add-iam-policy-binding", f"--member={sa(n)}", "--role=roles/bigquery.dataViewer", f"{P}:{view}")
print("sandbox provisioned in", P)
