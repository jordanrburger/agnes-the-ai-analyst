#!/usr/bin/env python3
import argparse
import ast
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from leak_scan import harvest_identifiers

REPO = Path(__file__).resolve().parents[2]
DOCS_DIR = REPO / "app" / "user_docs"
SWITCHES_FILE = REPO / "app" / "switches.py"
GATES_FILE = REPO / "app" / "documentation.py"

BRAND = "Agnes"
SERVER_URL = "https://your-agnes.example.com"
PLACEHOLDER_HOST = "your-agnes.example.com"

INTERNAL_ADMIN_PAGES = {
    "ops-export": "operator-only daily export of instance operating numbers to the vendor's own storage bucket",
}

SECTION_ORDER = [
    "Getting started",
    "Working with data",
    "Building with Agnes",
    "Using Agnes in your tools",
    "Help and privacy",
    "For admins",
]

CODE_LANG_DROP = {
    "sql",
    "yaml",
    "yml",
    "json",
    "jsonc",
    "toml",
    "ini",
    "python",
    "py",
    "typescript",
    "ts",
    "javascript",
    "js",
    "tsx",
    "jsx",
    "http",
    "xml",
    "html",
    "css",
    "hcl",
    "terraform",
    "dockerfile",
    "env",
    "dotenv",
    "csv",
    "graphql",
    "jinja",
    "jinja2",
    "swift",
    "go",
    "rust",
    "conf",
    "nginx",
    "properties",
    "diff",
    "mermaid",
    "text",
    "txt",
    "",
}
CODE_LANG_SHELL = {"bash", "sh", "shell", "zsh", "console", "powershell", "ps1", "pwsh", "cmd", "bat"}
SAFE_COMMANDS = (
    "agnes ",
    "agnes\n",
    "claude ",
    "codex ",
    "pip ",
    "pipx ",
    "uv tool ",
    "brew ",
    "winget ",
    "npm install -g ",
    "npx ",
)
UNSAFE_IN_COMMAND = re.compile(
    r"(/opt/|/var/|/etc/|/srv/|/data/|DATA_DIR|instance\.yaml|\.env\b|docker|kubectl|gcloud|psql|duckdb|"
    r"curl |wget |ssh |systemctl|sudo |export [A-Z_]+=|[A-Z][A-Z0-9_]{3,}=|\bsrc/|\bapp/|\bconfig/|"
    r"\bSELECT\b|\bFROM\b|\bINSERT\b|\bUPDATE\b|\bDELETE\b|\bCREATE\b|token|secret|password|Bearer|"
    r"\{\{|\}\}|https?://|python3? |\.py\b|alembic|pytest|git clone|mkdir|cat |echo |chmod|ln -s|cp |mv |rm |~/|\$HOME|\|)",
    re.IGNORECASE,
)

FENCE_RE = re.compile(r"^([ \t]*)(```|~~~)([^\n]*)\n(.*?)^\1\2[ \t]*$\n?", re.MULTILINE | re.DOTALL)
FRONT_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
LINK_RE = re.compile(r"(!?)\[((?:[^\[\]]|\[[^\]]*\])*)\]\(([^)\s]+)(\s+\"[^\"]*\")?\)")
INLINE_CODE_RE = re.compile(r"`([^`\n]+(?:\n[^`\n]+)?)`")

HOST_RE = re.compile(
    r"\b(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+"
    r"(?:keboola\.(?:dev|systems|cloud|com)|keboola\.ai|agnes\.example\.com|groupondev\.com|kbc\.io)\b",
    re.IGNORECASE,
)
PUBLIC_HOSTS = {"www.keboola.com", "keboola.com", "help.keboola.com", "developers.keboola.com"}
LOCALHOST_RE = re.compile(r"\b(?:localhost|127\.0\.0\.1|0\.0\.0\.0)(?::\d+)?(?:/[^\s)`]*)?")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PATH_RE = re.compile(
    r"`[^`\n]*(?:(?<![~./\w])(?:app|src|config|connectors|services|scripts|migrations|web|cli|infra|tests|docs)/[A-Za-z0-9_./-]+"
    r"|(?<![~\w.])/(?:opt|var|etc|srv|data|home|tmp|usr)/[A-Za-z0-9_./-]*|DATA_DIR[^`]*|\binstance\.ya?ml\b"
    r"|[A-Za-z0-9_-]+\.(?:py|tsx?|toml|duckdb|parquet|sql|env)\b)[^`\n]*`"
)
ENV_VAR_RE = re.compile(r"`AGNES_[A-Z0-9_]+(?:=[^`]*)?`")
DOTTED_KEY_RE = re.compile(r"`[a-z][a-z0-9_]*(?:\.[a-z0-9_]+){1,}(?:[:=][^`]*)?`")
SNAKE_CODE_RE = re.compile(r"`[a-z][a-z0-9]*(?:_[a-z0-9]+){1,}(?:\(\))?`")


def literal(node):
    try:
        return ast.literal_eval(node)
    except Exception:
        return None


def load_switches():
    tree = ast.parse(SWITCHES_FILE.read_text())
    switches = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Switch":
            kw = {k.arg: k.value for k in node.keywords if k.arg}
            name = literal(kw.get("name"))
            if not name:
                continue
            switches[name] = {
                "purpose": literal(kw.get("purpose")),
                "default": literal(kw.get("default")),
                "keys": tuple(literal(kw.get("config_keys")) or ()),
            }
    return switches


def is_off_by_default(sw):
    d = sw["default"]
    return d is False or d is None or d == 0 or (isinstance(d, str) and d.lower() in {"off", "false", "0", ""})


class Resolver:
    def __init__(self, switches):
        self.switches = switches
        self.by_keys = {s["keys"]: n for n, s in switches.items() if s["keys"]}
        self.trees = {}

    def module_file(self, module):
        base = REPO.joinpath(*module.split("."))
        for cand in (base.with_suffix(".py"), base / "__init__.py"):
            if cand.is_file():
                return cand
        return None

    def tree(self, path):
        if path not in self.trees:
            self.trees[path] = ast.parse(path.read_text())
        return self.trees[path]

    def module_imports(self, tree, path):
        names, modules = {}, {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                for a in node.names:
                    sub = self.module_file(f"{node.module}.{a.name}")
                    if sub:
                        modules[a.asname or a.name] = sub
                    else:
                        names[a.asname or a.name] = (node.module, a.name)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    f = self.module_file(a.name)
                    if f:
                        modules[a.asname or a.name.split(".")[-1]] = f
        return names, modules

    def find_def(self, path, name):
        for node in self.tree(path).body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
                return node
        return None

    def keys_switch(self, args):
        keys = tuple(a for a in (literal(x) for x in args) if isinstance(a, str))
        if keys in self.by_keys:
            return self.by_keys[keys]
        return None

    def constant_switches(self, path, fn):
        consts = {}
        for node in self.tree(path).body:
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        consts[t.id] = literal(node.value)
        found = set()
        for node in ast.walk(fn):
            if isinstance(node, ast.Name) and node.id in consts:
                v = consts[node.id]
                values = v if isinstance(v, (tuple, list, set, frozenset)) else (v,)
                found |= {x for x in values if isinstance(x, str) and x in self.switches}
        return found

    def resolve(self, path, name, depth=0, seen=None):
        seen = set() if seen is None else seen
        key = (str(path), name)
        if key in seen or depth > 5:
            return set()
        seen.add(key)
        fn = self.find_def(path, name)
        if fn is None:
            return set()
        names, modules = self.module_imports(self.tree(path), path)
        local_names, local_modules = self.module_imports(fn, path)
        names.update(local_names)
        modules.update(local_modules)
        found = set()
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            callee = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
            if callee in {"switch_value", "get_switch", "switch_enabled", "switch_on_for"} and node.args:
                v = literal(node.args[0])
                if isinstance(v, str) and v in self.switches:
                    found.add(v)
                else:
                    found |= self.constant_switches(path, fn)
                continue
            if callee in {"feature_enabled", "get_value"} and node.args:
                s = self.keys_switch(node.args)
                if s:
                    found.add(s)
                continue
            if isinstance(f, ast.Name):
                if f.id in names:
                    mod, orig = names[f.id]
                    mf = self.module_file(mod)
                    if mf:
                        found |= self.resolve(mf, orig, depth + 1, seen)
                elif self.find_def(path, f.id):
                    found |= self.resolve(path, f.id, depth + 1, seen)
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in modules:
                found |= self.resolve(modules[f.value.id], f.attr, depth + 1, seen)
        return found


def gate_switches(switches):
    resolver = Resolver(switches)
    tree = ast.parse(GATES_FILE.read_text())
    gates = {}
    for node in tree.body:
        target = None
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", None) == "FEATURE_GATES":
            target = node.value
        elif isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "FEATURE_GATES" for t in node.targets):
            target = node.value
        if isinstance(target, ast.Dict):
            for k, v in zip(target.keys, target.values):
                gate = literal(k)
                fn = getattr(v, "id", None)
                if gate and fn:
                    found = resolver.resolve(GATES_FILE, fn)
                    if not found and gate in switches:
                        found = {gate}
                    gates[gate] = sorted(found)
    return gates


def parse_page(path):
    text = path.read_text()
    m = FRONT_RE.match(text)
    meta = {}
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                meta[k.strip()] = v
        body = text[m.end() :]
    else:
        body = text
    return meta, body


def fill_placeholders(text):
    text = re.sub(r"\{\{\s*brand\s*\}\}", BRAND, text)
    text = re.sub(r"\{\{\s*server_url\s*\}\}", SERVER_URL, text)
    return text


def command_lines_ok(code):
    lines = [l.strip() for l in code.strip().splitlines() if l.strip()]
    if not lines:
        return False
    for line in lines:
        cmd = line[2:] if line.startswith("$ ") else line
        if cmd.startswith("#"):
            return False
        if not cmd.startswith(SAFE_COMMANDS) and cmd != "agnes":
            return False
        if UNSAFE_IN_COMMAND.search(cmd):
            return False
        if re.search(r"--[a-z-]*(?:token|key|secret|password|url|host)\b", cmd, re.IGNORECASE):
            return False
    return True


def rewrite_fences(body):
    def repl(m):
        indent, info, code = m.group(1), m.group(3).strip().lower(), m.group(4)
        lang = info.split()[0] if info else ""
        if lang in CODE_LANG_SHELL or lang == "":
            if command_lines_ok(code):
                lines = [l.strip() for l in code.strip().splitlines() if l.strip()]
                out = "\n".join(indent + l for l in lines)
                return f"{indent}```bash\n{out}\n{indent}```\n"
        return f"{indent}*(Technical example omitted from the public copy.)*\n"

    return FENCE_RE.sub(repl, body)


INTERNAL_NAMES = {}


def internal_names():
    if not INTERNAL_NAMES:
        camel, funcs, _, _ = harvest_identifiers()
        INTERNAL_NAMES["camel"] = camel
        INTERNAL_NAMES["funcs"] = funcs
    return INTERNAL_NAMES


def scrub_inline(text):
    text = HOST_RE.sub(lambda m: m.group(0) if m.group(0).lower() in PUBLIC_HOSTS else PLACEHOLDER_HOST, text)
    text = LOCALHOST_RE.sub(PLACEHOLDER_HOST, text)
    text = re.sub(r"(?<![\w.-])agnes\.example\.com", PLACEHOLDER_HOST, text)
    text = EMAIL_RE.sub(lambda m: m.group(0) if m.group(0).endswith("example.com") else "someone@example.com", text)

    def code_repl(m):
        inner = m.group(1)
        if re.match(r"(?:(?:GET|POST|PUT|PATCH|DELETE)\s+)?/api/", inner):
            return "the REST API"
        if re.match(r'\s*\{\s*"', inner) and (inner.count('":') >= 2 or "[" in inner):
            return "a JSON body"
        if inner.startswith(("agnes ", "/")) and not re.search(
            r"\.(py|ts|tsx|yaml|yml|duckdb|parquet|json|sql|sh)\b", inner
        ):
            if inner.startswith("/") and re.match(r"/(opt|var|etc|srv|data|home|tmp|usr)/", inner):
                return "the server's data directory"
            return m.group(0)
        if ENV_VAR_RE.fullmatch(m.group(0)):
            return "a server setting"
        if re.match(r"scripts/", inner):
            return "a maintenance script"
        if PATH_RE.fullmatch(m.group(0)):
            return "a server file"
        names = internal_names()
        if re.fullmatch(r"_?[a-z][a-z0-9_]*", inner) and inner in names["funcs"]:
            return inner.strip("_").replace("_", " ")
        kv = re.fullmatch(r"(_?[a-z][a-z0-9_]*)\s*[:=]\s*([^\s`]+)", inner)
        if kv and kv.group(1) in names["funcs"]:
            return f"{kv.group(1).strip('_').replace('_', ' ')} set to {kv.group(2)}"
        if inner in names["camel"]:
            return " ".join(re.findall(r"[A-Z][a-z0-9]*", inner)).lower()
        if DOTTED_KEY_RE.fullmatch(m.group(0)) and not re.search(
            r"\.(com|org|io|net|dev|md|csv|xlsx|pdf|docx|json|ya?ml|txt|sh|log|zip|png|html)\b", inner
        ):
            return "an instance setting"
        if re.search(r"\b(SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER|DROP)\b\s", inner):
            return "a query"
        return m.group(0)

    text = INLINE_CODE_RE.sub(code_repl, text)
    return text


def rewrite_links(body, kept):
    def repl(m):
        bang, label, target, title = m.group(1), m.group(2), m.group(3), m.group(4) or ""
        if bang:
            return ""
        t = target
        if t.startswith("#"):
            return m.group(0)
        dm = re.match(r"^/documentation/([a-z0-9-]+)(#[A-Za-z0-9_-]+)?$", t)
        if dm:
            slug, anchor = dm.group(1), dm.group(2) or ""
            if slug in kept:
                return f"[{label}]({slug}.md{anchor}{title})"
            return label
        rm = re.match(r"^(?:\./)?([a-z0-9-]+)\.md(#[A-Za-z0-9_-]+)?$", t)
        if rm:
            slug, anchor = rm.group(1), rm.group(2) or ""
            if slug in kept:
                return f"[{label}]({slug}.md{anchor}{title})"
            return label
        if re.match(r"^https?://", t):
            host = re.sub(r"^https?://", "", t).split("/")[0].lower()
            if HOST_RE.fullmatch(host) and host not in PUBLIC_HOSTS:
                return label
            if host.startswith(("localhost", "127.", "0.0.0.0")):
                return label
            if host in {"github.com", "www.github.com"} and "keboola" in t.lower():
                return label
            return m.group(0)
        return label

    return LINK_RE.sub(repl, body)


def tidy(text):
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"


def build(target):
    switches = load_switches()
    gates = gate_switches(switches)
    pages = {}
    dropped = {}
    for path in sorted(DOCS_DIR.glob("*.md")):
        slug = path.stem
        meta, body = parse_page(path)
        req = meta.get("requires")
        if slug in INTERNAL_ADMIN_PAGES:
            dropped[slug] = "internal: " + INTERNAL_ADMIN_PAGES[slug]
            continue
        if req:
            off = [
                s for s in gates.get(req, []) if switches[s]["purpose"] == "rollout" and is_off_by_default(switches[s])
            ]
            if off:
                dropped[slug] = "behind rollout switch off by default: " + ", ".join(off)
                continue
        pages[slug] = (meta, body)

    kept = set(pages)
    out_dir = Path(target) / "user-guide"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    index = {}
    for slug, (meta, body) in sorted(pages.items()):
        title = fill_placeholders(meta.get("title", slug))
        summary = scrub_inline(fill_placeholders(meta.get("summary", "")))
        section = fill_placeholders(meta.get("section", "Other"))
        text = fill_placeholders(body)
        text = rewrite_fences(text)
        text = rewrite_links(text, kept)
        text = scrub_inline(text)
        header = f"# {title}\n\n"
        if summary:
            header += f"{summary}\n\n"
        if meta.get("audience") == "admin":
            header += "Audience: administrators.\n\n"
        (out_dir / f"{slug}.md").write_text(tidy(header + text))
        try:
            order = int(meta.get("order", "999"))
        except ValueError:
            order = 999
        index.setdefault(section, []).append((order, slug, title, summary))

    lines = [
        "# Agnes user guide",
        "",
        "The end-user and administrator documentation that ships inside every Agnes instance, "
        "grouped by topic. Links inside the pages that pointed to screens of a running instance "
        "are shown as plain text.",
        "",
    ]
    sections = sorted(index, key=lambda s: (SECTION_ORDER.index(s) if s in SECTION_ORDER else 99, s))
    for section in sections:
        lines.append(f"## {section}")
        lines.append("")
        for _, slug, title, summary in sorted(index[section]):
            lines.append(f"- [{title}]({slug}.md): {summary}" if summary else f"- [{title}]({slug}.md)")
        lines.append("")
    (out_dir / "README.md").write_text(tidy("\n".join(lines)))
    return pages, dropped, gates


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("target")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--gates", action="store_true")
    args = ap.parse_args()
    pages, dropped, gates = build(args.target)
    if args.gates:
        print(json.dumps(gates, indent=2, sort_keys=True))
    if args.report:
        print(f"copied {len(pages)}")
        for slug in sorted(dropped):
            print(f"dropped {slug}: {dropped[slug]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
