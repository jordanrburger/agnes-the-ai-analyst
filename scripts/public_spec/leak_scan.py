#!/usr/bin/env python3
import argparse
import ast
import collections
import fnmatch
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CODE_ROOTS = ["app", "src", "connectors", "cli", "services"]
TS_ROOTS = ["web/src"]
SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", "dist", "build", "data", "scratchpad"}
TEXT_SUFFIXES = {".md", ".txt", ".json", ".yaml", ".yml", ".mmd", ".html", ".csv", ".toml", ""}
DICT_FILE = Path("/usr/share/dict/words")

PUBLIC_KEBOOLA_HOSTS = {"keboola.com", "www.keboola.com", "help.keboola.com", "developers.keboola.com"}
SAFE_EMAIL_DOMAINS = {"example.com", "example.org", "example.net", "anthropic.com"}
BOT_AUTHORS = {"github", "claude", "probe", "test", "demo", "x", "agnes", "keboola", "fabro"}
CUSTOMER_STOP = {"agnes", "keboola", "internal", "corp", "private", "org", "foundation", "example", "admin"}

SQL_RE = re.compile(
    r"\b(?:SELECT\b[\s\S]{0,200}?\bFROM\b|INSERT\s+INTO\b|UPDATE\s+\w+\s+SET\b|DELETE\s+FROM\b|"
    r"CREATE\s+(?:TABLE|INDEX|VIEW|SCHEMA|UNIQUE)\b|ALTER\s+TABLE\b|DROP\s+(?:TABLE|INDEX|VIEW)\b|"
    r"\bJOIN\s+\w+\s+ON\b|\bGROUP\s+BY\b|\bWHERE\s+\w+\s*(?:=|IN\b|LIKE\b))",
    re.IGNORECASE,
)
HOST_RE = re.compile(r"\b(?:[a-z0-9-]+\.)*keboola\.(?:dev|systems|com|cloud|ai|io)\b", re.IGNORECASE)
OTHER_HOST_RE = re.compile(
    r"\b(?:localhost|127\.0\.0\.1|0\.0\.0\.0)(?::\d{2,5})\b|\b[a-z0-9-]+\.(?:internal|corp|lan)\b(?=[:/\s]|$)"
    r"|\b[\w.-]+\.iam\.gserviceaccount\.com\b|\b[\w-]+\.run\.app\b|\b[\w-]+\.ts\.net\b",
    re.IGNORECASE,
)
PROJECT_RE = re.compile(r"\b(?:prj|gcp)-[a-z0-9]+(?:-[a-z0-9]+)+\b|\bprojects/[a-z][a-z0-9-]{5,29}\b")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})\b")
SECRET_RES = [
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b"),
    re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{24,}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(
        r"(?i)\b(?:token|secret|password|api[_-]?key|passwd)\b\s*[:=]\s*[\"']?(?!your-|<|\$\{|example)[A-Za-z0-9/+_.-]{16,}"
    ),
    re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9/]+"),
]
FENCE_RE = re.compile(r"^[ \t]*(```|~~~)")


def strip_accents(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def dictionary():
    if DICT_FILE.is_file():
        return {w.strip().lower() for w in DICT_FILE.read_text(errors="ignore").splitlines()}
    return set()


def prose_words():
    words = set()
    for doc in sorted((REPO / "app" / "user_docs").glob("*.md")) + [REPO / "GLOSSARY.md"]:
        words |= {w.lower() for w in re.findall(r"[A-Za-z]{3,}", doc.read_text(errors="ignore"))}
    return words


def iter_files(root, suffixes):
    for p in sorted(root.rglob("*")):
        if p.is_file() and not (set(p.relative_to(root).parts) & SKIP_DIRS) and p.suffix in suffixes:
            yield p


def harvest_identifiers():
    classes, funcs, modules, tools = set(), set(), set(), set()
    code_words = collections.Counter()
    for top in CODE_ROOTS:
        base = REPO / top
        if not base.is_dir():
            continue
        for p in iter_files(base, {".py"}):
            rel = p.relative_to(REPO).with_suffix("")
            parts = list(rel.parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            if len(parts) >= 2:
                modules.add(".".join(parts))
            source = p.read_text(errors="ignore")
            code_words.update({w.lower() for w in re.findall(r"[A-Za-z]{4,}", source)})
            try:
                tree = ast.parse(source)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    classes.add(node.name)
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    funcs.add(node.name)
                    for d in node.decorator_list:
                        target = d.func if isinstance(d, ast.Call) else d
                        dname = target.id if isinstance(target, ast.Name) else getattr(target, "attr", "")
                        if dname == "tool":
                            tools.add(node.name)
    ts_re = re.compile(
        r"\bexport\s+(?:default\s+)?(?:async\s+)?(?:function|class|const|interface|type|enum)\s+([A-Za-z_][A-Za-z0-9_]*)"
    )
    for top in TS_ROOTS:
        base = REPO / top
        if base.is_dir():
            for p in iter_files(base, {".ts", ".tsx"}):
                source = p.read_text(errors="ignore")
                code_words.update({w.lower() for w in re.findall(r"[A-Za-z]{4,}", source)})
                for m in ts_re.finditer(source):
                    name = m.group(1)
                    (classes if name[0].isupper() else funcs).add(name)
    camel = {c for c in classes if len(c) >= 8 and len(re.findall(r"[A-Z][a-z0-9]+", c)) >= 2 and not c.isupper()}
    snake = {f for f in funcs if f.count("_") >= 2 or (f.startswith("_") and len(f) >= 6)}
    camel_funcs = {f for f in funcs if len(f) >= 10 and re.fullmatch(r"[a-z]+(?:[A-Z][a-z0-9]+){2,}", f)}
    return camel, (snake | camel_funcs) - tools, modules, code_words


def harvest_paths():
    pairs = set()
    for top in sorted(REPO.iterdir()):
        if top.name.startswith(".") and top.name not in {".claude", ".github"}:
            continue
        if top.name in SKIP_DIRS:
            continue
        if top.is_dir() and top.name != ".claude":
            for second in sorted(top.iterdir()):
                if second.name not in SKIP_DIRS and not second.name.startswith("."):
                    pairs.add(f"{top.name}/{second.name}")
    return pairs


def harvest_people(words, prose=frozenset()):
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO), "log", "--format=%an%n%cn"], capture_output=True, text=True, check=True
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return set()
    names = set()
    for raw in set(out.splitlines()):
        n = raw.strip()
        if not n or "[bot]" in n or n.lower() in BOT_AUTHORS or "bot" in n.lower().split():
            continue
        if re.search(r"(?i)runtime|merge|fixes|agnes|keboola", n):
            continue
        tokens = n.split()
        if len(tokens) >= 2:
            names.add(n)
            names.add(strip_accents(n))
            last = tokens[-1]
            if len(last) >= 5 and strip_accents(last).lower() not in words:
                names.add(last)
                names.add(strip_accents(last))
        else:
            t = tokens[0]
            if len(t) >= 5 and strip_accents(t).lower() not in words | prose:
                names.add(t)
                names.add(strip_accents(t))
            m = re.fullmatch(r"([A-Z][a-z]+)([A-Z][a-z]+)", t)
            if m:
                names.add(f"{m.group(1)} {m.group(2)}")
    return names


def harvest_customers(words, code_words):
    tokens = set()
    for f in [REPO / "CLAUDE.local.md", REPO.parent.parent.parent / "CLAUDE.local.md"]:
        if f.is_file():
            for line in f.read_text(errors="ignore").splitlines():
                if line.lower().startswith("vendor_tokens:"):
                    tokens |= {t.strip() for t in line.split(":", 1)[1].split("|") if t.strip()}
    doc_files = []
    for d in ["docs", "dev_docs", ".claude"]:
        if (REPO / d).is_dir():
            doc_files += list(iter_files(REPO / d, {".md"}))
    doc_files += [REPO / "CHANGELOG.md"]
    guard_re = re.compile(r"grep\s+-[A-Za-z]*E[A-Za-z]*\s+'([^']*prj-[^']*)'")
    slug_re = re.compile(r"\bagnes-infra-([a-z][a-z0-9]{3,})\b")
    context_re = re.compile(r"(?i)\b(?:customer|client|pilot|prospect|tenant)s?\b")
    safe_text = ""
    for p in list((REPO / "app" / "user_docs").glob("*.md")) + [
        REPO / "GLOSSARY.md",
        REPO / "README.md",
        REPO / "uv.lock",
    ]:
        if p.is_file():
            safe_text += p.read_text(errors="ignore").lower()
    for p in sorted(REPO.iterdir()):
        if p.is_file() and p.suffix not in {".md", ".out"}:
            safe_text += p.name.lower() + " " + p.read_text(errors="ignore").lower()
    safe_words = set(re.findall(r"[a-z0-9]+", safe_text))
    near = collections.defaultdict(set)
    for p in doc_files:
        if not p.is_file():
            continue
        text = p.read_text(errors="ignore")
        for m in guard_re.finditer(text):
            for alt in m.group(1).split("|"):
                w = re.sub(r"[^A-Za-z]", "", alt.split("\\")[0].split("@")[-1].split(".")[0])
                if len(w) >= 4 and w.lower() not in CUSTOMER_STOP and w.lower() not in words:
                    tokens.add(w)
        for m in slug_re.finditer(text):
            if m.group(1) not in {"keboola", "template", "test", "example"}:
                tokens.add(m.group(1))
        for m in context_re.finditer(text):
            window = text[max(0, m.start() - 120) : m.end() + 120]
            for w in re.findall(r"\b[A-Z][a-z]{3,}\b", " ".join(window.split()[1:-1])):
                lw = w.lower()
                if (
                    lw in words
                    or lw.rstrip("s") in words
                    or lw in safe_words
                    or lw in CUSTOMER_STOP
                    or code_words[lw] >= 3
                ):
                    continue
                near[w].add(str(p))
    tokens |= {w for w, files in near.items() if len(files) >= 2}
    return {t for t in tokens if t.lower() not in safe_words}


def harvest_projects():
    ids = set()
    pat = re.compile(
        r"(?i)(?:gcp project|project_id|project id|--project[= ]|project\s*=)\s*[`\"']?([a-z][a-z0-9-]{5,29})[`\"']?"
    )
    for d in ["docs", "dev_docs", "infra", ".claude", ".github"]:
        base = REPO / d
        if not base.is_dir():
            continue
        for p in iter_files(base, {".md", ".tf", ".tfvars", ".yml", ".yaml", ".sh"}):
            for m in pat.finditer(p.read_text(errors="ignore")):
                v = m.group(1)
                if (
                    "-" in v
                    and re.fullmatch(r"[a-z][a-z0-9-]*[a-z0-9]", v)
                    and not re.search(r"example|my-|your-|shared-vertex|project-id|xxx|<", v)
                ):
                    ids.add(v)
    return ids


def load_allow(target):
    allow = []
    f = target / ".leak-allow"
    if f.is_file():
        for line in f.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "::" in line:
                glob, text = line.split("::", 1)
                allow.append((glob.strip(), text.strip()))
            else:
                allow.append(("*", line))
    return allow


def allowed(allow, rel, line, match):
    for glob, text in allow:
        if fnmatch.fnmatch(rel, glob) and (text == "*" or text == match or text in line):
            return True
    return False


def word_re(terms, flags=0):
    terms = sorted({t for t in terms if t}, key=len, reverse=True)
    if not terms:
        return None
    return re.compile(r"(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(t) for t in terms) + r")(?![A-Za-z0-9_])", flags)


def scan(target, show=False):
    words = dictionary()
    camel, funcs, modules, code_words = harvest_identifiers()
    paths = harvest_paths()
    people = harvest_people(words, prose_words())
    customers = harvest_customers(words, code_words)
    projects = harvest_projects()
    if show:
        print("people:", ", ".join(sorted(people)))
        print("customers:", ", ".join(sorted(customers)))
        print("projects:", ", ".join(sorted(projects)))
        print(f"identifiers: {len(camel)} classes, {len(funcs)} functions, {len(modules)} modules, {len(paths)} paths")
    class_re = word_re(camel)
    func_re = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)(?=\s*\(|\b)")
    module_re = word_re(modules)
    path_re = re.compile(
        r"(?<![A-Za-z0-9_.-])("
        + "|".join(re.escape(p) for p in sorted(paths, key=len, reverse=True))
        + r")(?=[/\s`'\")\]:,.]|$)"
    )
    people_re = word_re(people)
    customer_re = word_re(customers, re.IGNORECASE)
    project_re = word_re(projects)
    allow = load_allow(target)
    findings = []
    for p in iter_files(target, TEXT_SUFFIXES):
        rel = str(p.relative_to(target))
        if rel in {".leak-allow"} or rel.startswith(".manifest-") or rel == ".BRIEF.md":
            continue
        in_code = False
        for no, line in enumerate(p.read_text(errors="ignore").splitlines(), 1):
            if FENCE_RE.match(line):
                in_code = not in_code
                continue
            hits = []
            if in_code and SQL_RE.search(line):
                hits.append(("sql-in-code", SQL_RE.search(line).group(0)))
            for m in HOST_RE.finditer(line):
                if m.group(0).lower() not in PUBLIC_KEBOOLA_HOSTS:
                    hits.append(("internal-host", m.group(0)))
            for m in OTHER_HOST_RE.finditer(line):
                hits.append(("internal-host", m.group(0)))
            for m in PROJECT_RE.finditer(line):
                hits.append(("cloud-project", m.group(0)))
            if project_re:
                for m in project_re.finditer(line):
                    hits.append(("cloud-project", m.group(0)))
            for m in EMAIL_RE.finditer(line):
                dom = m.group(1).lower()
                if not any(dom == d or dom.endswith("." + d) for d in SAFE_EMAIL_DOMAINS) and not m.group(
                    0
                ).lower().startswith("noreply@"):
                    hits.append(("email", m.group(0)))
            for rx in SECRET_RES:
                for m in rx.finditer(line):
                    hits.append(("secret", m.group(0)[:40]))
            if class_re:
                for m in class_re.finditer(line):
                    if re.match(r"\.[A-Z]", line[m.end() : m.end() + 2]):
                        continue
                    hits.append(("internal-identifier", m.group(0)))
            for m in func_re.finditer(line):
                name = m.group(1)
                if name in funcs:
                    nxt = line[m.end() : m.end() + 2].lstrip()
                    prev = line[max(0, m.start() - 1) : m.start()]
                    if nxt.startswith("(") or prev == "." or name.startswith("_") or "`" in prev:
                        hits.append(("internal-identifier", name))
            if module_re:
                for m in module_re.finditer(line):
                    if "." in m.group(0) and m.group(0).split(".")[0] in CODE_ROOTS:
                        hits.append(("internal-module", m.group(0)))
            for m in path_re.finditer(line):
                hits.append(("private-path", m.group(1)))
            if people_re:
                for m in people_re.finditer(line):
                    hits.append(("person-name", m.group(0)))
            if customer_re:
                for m in customer_re.finditer(line):
                    hits.append(("customer-name", m.group(0)))
            seen = set()
            for kind, text in hits:
                if (kind, text) in seen or allowed(allow, rel, line, text):
                    continue
                seen.add((kind, text))
                findings.append((rel, no, kind, text))
    return findings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("target")
    ap.add_argument("--show-denylists", action="store_true")
    args = ap.parse_args()
    target = Path(args.target).resolve()
    findings = scan(target, args.show_denylists)
    for rel, no, kind, text in findings:
        print(f"{rel}:{no}: {kind}: {text}")
    if findings:
        print(f"{len(findings)} finding(s)", file=sys.stderr)
        return 1
    print("clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
