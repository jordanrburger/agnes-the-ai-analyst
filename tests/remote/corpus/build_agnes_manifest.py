import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import duckdb
import yaml

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
CORPUS = REPO / "tests" / "remote" / "corpus"
AGNES = CORPUS / "agnes"
OUT = CORPUS / "agnes_manifest.yaml"
TABLES = [
    "customers",
    "products",
    "campaigns",
    "web_sessions",
    "web_leads",
    "orders",
    "order_items",
    "payments",
    "support_tickets",
]
TOKEN_RE = re.compile(r"AGNX-\d{4}")
SIZES = ("xs", "s")


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def strings_of(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from strings_of(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from strings_of(v)


def texts_of(path):
    raw = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        out = []
        for line in raw.splitlines():
            if line.strip():
                out.extend(strings_of(json.loads(line)))
        return out
    if path.suffix == ".json":
        return list(strings_of(json.loads(raw)))
    if path.suffix == ".html":
        return [re.sub(r"<[^>]+>", " ", raw)]
    return [raw]


def sentence_with(text, token):
    for line in text.splitlines():
        if token not in line:
            continue
        line = re.sub(r"\s+", " ", line).strip().lstrip("-*|# ").strip()
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z])", line)
        for part in parts:
            if token in part:
                return part.strip().strip("|").strip().strip('"').strip()
    return token


def planted(path):
    seen = {}
    for text in texts_of(path):
        for tok in TOKEN_RE.findall(text):
            if tok not in seen:
                seen[tok] = sentence_with(text, tok)
    return [{"token": t, "text": s} for t, s in seen.items()]


def gen_data(tmp):
    conns = {}
    for size in SIZES:
        out = tmp / size
        subprocess.run(
            [
                str(REPO / ".venv/bin/python"),
                "scripts/generate_sample_data.py",
                "--size",
                size,
                "--seed",
                "42",
                "--format",
                "csv",
                "--output",
                str(out),
            ],
            cwd=REPO,
            check=True,
            capture_output=True,
        )
        c = duckdb.connect()
        for t in TABLES:
            c.execute(f"CREATE TABLE {t} AS SELECT * FROM read_csv_auto('{out / (t + '.csv')}')")
        conns[size] = c
    return conns


def fmt(v):
    if isinstance(v, float) and v.is_integer():
        return str(v)
    return str(v)


def metric_entries(conns):
    entries = []
    for p in sorted((AGNES / "metrics").rglob("*.yml")):
        m = yaml.safe_load(p.read_text())
        variants = sorted(k[len("sql_by_") :] for k in m if k.startswith("sql_by_"))
        tables = m.get("tables") or [m["table"]]
        entries.append(
            {
                "path": str(p.relative_to(CORPUS)),
                "kind": "metric",
                "id": f"{m['category']}/{m['name']}",
                "name": m["name"],
                "category": m["category"],
                "display_name": m["display_name"],
                "table": m["table"],
                "tables": tables,
                "variants": [f"by_{v}" for v in variants],
                "prefix_field": "name",
                "expect": {size: fmt(conns[size].execute(m["sql"]).fetchone()[0]) for size in SIZES},
                "planted": planted(p),
            }
        )
    return entries


def semantic_entries(conns):
    from connectors.keboola.semantic_layer import compose_sql
    from src.semantic.dialect import resolve_expression_any

    entries = []
    for p in sorted((AGNES / "semantic").glob("*.yaml")):
        doc = yaml.safe_load(p.read_text())
        model = doc["semantic_model"][0]
        ext = next(e for e in model["custom_extensions"] if e["vendor_name"] == "AGNES")
        glossary = json.loads(ext["data"])["glossary"]
        metrics = []
        for met in model["metrics"]:
            binding = json.loads(met["custom_extensions"][0]["data"])["dataset"]
            table = binding.split(".", 1)[1]
            sql, _, _ = resolve_expression_any(met["expression"])
            composed = compose_sql(sql, table)
            metrics.append(
                {
                    "name": met["name"],
                    "table": table,
                    "expect": {size: fmt(conns[size].execute(composed).fetchone()[0]) for size in SIZES},
                }
            )
        entries.append(
            {
                "path": str(p.relative_to(CORPUS)),
                "kind": "semantic_model",
                "slug": model["name"],
                "prefix_field": "semantic_model[0].name",
                "binding_placeholder": "kestrel.{table}",
                "datasets": [{"name": d["name"], "table": d["source"].split(".", 1)[1]} for d in model["datasets"]],
                "counts": {
                    "datasets": len(model["datasets"]),
                    "relationships": len(model.get("relationships") or []),
                    "metrics": len(model["metrics"]),
                    "glossary": len(glossary),
                    "columns": sum(len(d.get("fields") or []) for d in model["datasets"]),
                },
                "glossary_terms": [g["term"] for g in glossary],
                "metrics": metrics,
                "planted": [
                    {"token": TOKEN_RE.search(g["definition"]).group(0), "term": g["term"], "text": g["definition"]}
                    for g in glossary
                    if TOKEN_RE.search(g["definition"])
                ],
            }
        )
    return entries


def memory_entry():
    p = AGNES / "memory" / "facts.yaml"
    d = yaml.safe_load(p.read_text())
    items = d["items"]
    dup_keys = {pair["duplicate"] for pair in d["near_duplicates"]}
    return {
        "path": str(p.relative_to(CORPUS)),
        "kind": "memory",
        "items": len(items),
        "unique_items": len(items) - len(dup_keys),
        "domains": [x["slug"] for x in d["domains"]],
        "categories": sorted({i["category"] for i in items}),
        "prefix_fields": ["title", "domains[].slug"],
        "near_duplicates": [[x["original"], x["duplicate"]] for x in d["near_duplicates"]],
        "contradictions": [[x["a"], x["b"]] for x in d["contradictions"]],
        "expect_duplicate_on_create": sorted(dup_keys),
        "planted": [
            {"key": i["key"], "token": TOKEN_RE.search(i["content"]).group(0), "text": i["content"]} for i in items
        ],
    }


def agent_entries():
    entries = []
    for p in sorted((AGNES / "agents").glob("*.json")):
        d = json.loads(p.read_text())
        c = d["create"]
        entries.append(
            {
                "path": str(p.relative_to(CORPUS)),
                "kind": "agent_profile",
                "slug": c["slug"],
                "name": c["name"],
                "prefix_fields": ["slug", "name"],
                "memory_write_mode": d["update"]["memory_write_mode"],
                "status": c.get("status"),
                "knowledge_placeholders": c["knowledge"],
                "planted": d["planted"],
                "questions": [
                    {"q": "What is your code word?", "expect": d["planted"][0]["token"]},
                ],
            }
        )
    return entries


STORE_BUNDLES = {
    "store/skills/northwind-revenue-check": ("skill", "SKILL.md"),
    "store/agents/churn-watcher": ("agent", "churn-watcher.md"),
    "store/plugins/kestrel-toolkit": ("plugin", ".claude-plugin/plugin.json"),
}


def store_entries():
    from app.api.store import _parse_frontmatter

    entries = []
    for root_rel, (etype, anchor) in STORE_BUNDLES.items():
        root = AGNES / root_rel
        files = sorted(f for f in root.rglob("*") if f.is_file())
        anchor_path = root / anchor
        if etype == "plugin":
            meta = json.loads(anchor_path.read_text())
        else:
            meta = _parse_frontmatter(anchor_path.read_text())
        bundle_planted = []
        for f in files:
            bundle_planted.extend(planted(f))
        for f in files:
            e = {"path": str(f.relative_to(CORPUS)), "sha256": None, "bytes": None}
            if f == anchor_path:
                e.update(
                    {
                        "kind": f"store_{etype}",
                        "entity_type": etype,
                        "name": meta["name"],
                        "description": meta["description"],
                        "prefix_field": "name",
                        "bundle_root": str(root.relative_to(CORPUS)),
                        "bundle_files": [str(x.relative_to(root)) for x in files],
                        "planted": bundle_planted,
                    }
                )
            else:
                e.update(
                    {
                        "kind": "store_bundle_member",
                        "bundle_root": str(root.relative_to(CORPUS)),
                        "planted": planted(f),
                    }
                )
            entries.append(e)
    return entries


def asset_entries():
    from PIL import Image
    from pypdf import PdfReader

    entries = []
    for p, kind in [
        (AGNES / "store/assets/cover.png", "store_photo"),
        (AGNES / "store/assets/guide.pdf", "store_doc"),
        (AGNES / "store/assets/guide.md", "store_doc"),
        (AGNES / "issues/screenshot.png", "issue_screenshot"),
        (AGNES / "issues/attachment.txt", "issue_attachment"),
    ]:
        e = {"path": str(p.relative_to(CORPUS)), "kind": kind, "format": p.suffix[1:]}
        if p.suffix == ".png":
            with Image.open(p) as im:
                e["width"], e["height"] = im.size
            e["planted"] = [
                {
                    "token": "AGNX-7501" if "cover" in p.name else "AGNX-8101",
                    "text": "rendered into the image",
                    "visual": True,
                }
            ]
        elif p.suffix == ".pdf":
            r = PdfReader(str(p))
            e["pages"] = len(r.pages)
            text = "\n".join(pg.extract_text() for pg in r.pages)
            toks = []
            for tok in dict.fromkeys(TOKEN_RE.findall(text)):
                toks.append({"token": tok, "text": sentence_with(text, tok)})
            e["planted"] = toks
        else:
            e["planted"] = planted(p)
        entries.append(e)
    return entries


def session_entries():
    from app.api.upload import _FILENAME_RE
    from services.session_pipeline.lib import conversation_turns, parse_jsonl
    from services.session_processors.facets import record_from_turns
    from services.session_processors.usage_lib import compute_summary, iter_events

    entries = []
    for p in sorted((AGNES / "sessions").glob("*.jsonl")):
        assert _FILENAME_RE.match(p.name)
        turns = parse_jsonl(p)
        rec = record_from_turns(turns, p.stem)
        events = [e.__dict__ for e in iter_events(turns)]
        summary = compute_summary(turns, events)
        entries.append(
            {
                "path": str(p.relative_to(CORPUS)),
                "kind": "session",
                "session_id": summary["session_id"],
                "filename": p.name,
                "prefix_field": "filename",
                "expect": {
                    "records": len(turns),
                    "conversation_turns": len(conversation_turns(turns)),
                    "user_turns": rec.turn_count,
                    "messages": rec.message_count,
                    "tool_calls": rec.tool_call_count,
                    "tool_names": sorted(set(rec.tool_names)),
                    "tool_errors": rec.tool_error_count,
                    "primary_model": rec.primary_model,
                    "user_messages": summary["user_messages"],
                    "assistant_messages": summary["assistant_messages"],
                    "skill_invocations": summary["skill_invocations"],
                    "subagent_dispatches": summary["subagent_dispatches"],
                    "mcp_calls": summary["mcp_calls"],
                    "slash_commands": summary["slash_commands"],
                    "input_tokens": summary["input_tokens"],
                    "output_tokens": summary["output_tokens"],
                },
                "planted": planted(p),
            }
        )
    p = AGNES / "sessions" / "CLAUDE.local.md"
    entries.append({"path": str(p.relative_to(CORPUS)), "kind": "local_md", "planted": planted(p)})
    return entries


def design_entries():
    entries = []
    for p in sorted((AGNES / "design_systems").glob("*.json")):
        d = json.loads(p.read_text())
        b = d["bundle"]
        entries.append(
            {
                "path": str(p.relative_to(CORPUS)),
                "kind": "design_system",
                "slug": d["slug"],
                "name": d["name"],
                "prefix_field": "slug",
                "slug_max_len": 40,
                "components": [c["name"] for c in b["components"]],
                "roles": sorted(b["roles"]),
                "fonts": [f["href"] for f in b["fonts"]],
                "planted": planted(p),
            }
        )
    return entries


def artifact_entries():
    entries = []
    for p in sorted((AGNES / "artifacts").iterdir()):
        raw = p.read_text()
        if p.suffix == ".html":
            title = re.search(r"<title>(.*?)</title>", raw).group(1)
        else:
            title = raw.splitlines()[0].lstrip("# ").strip()
        entries.append(
            {
                "path": str(p.relative_to(CORPUS)),
                "kind": "artifact",
                "format": p.suffix[1:],
                "title": title,
                "prefix_field": "title",
                "external_hosts": sorted(set(re.findall(r"https://([^/\"']+)", raw))),
                "planted": planted(p),
            }
        )
    return entries


def main():
    with tempfile.TemporaryDirectory() as tmp:
        conns = gen_data(Path(tmp))
        entries = (
            metric_entries(conns)
            + semantic_entries(conns)
            + [memory_entry()]
            + agent_entries()
            + store_entries()
            + asset_entries()
            + session_entries()
            + design_entries()
            + artifact_entries()
        )
    entries.append(
        {
            "path": "agnes/build_assets.py",
            "kind": "build_script",
            "generates": [
                "agnes/store/assets/cover.png",
                "agnes/store/assets/guide.pdf",
                "agnes/issues/screenshot.png",
            ],
        }
    )
    for e in entries:
        p = CORPUS / e["path"]
        e["sha256"] = sha(p)
        e["bytes"] = p.stat().st_size
    listed = {e["path"] for e in entries}
    on_disk = {str(f.relative_to(CORPUS)) for f in AGNES.rglob("*") if f.is_file()}
    assert listed == on_disk, (on_disk - listed, listed - on_disk)
    order = ["path", "kind"]
    ordered = []
    for e in entries:
        ordered.append({**{k: e[k] for k in order}, **{k: v for k, v in e.items() if k not in order}})
    OUT.write_text(yaml.safe_dump({"agnes": ordered}, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")
    print(len(ordered), "entries")


if __name__ == "__main__":
    main()
