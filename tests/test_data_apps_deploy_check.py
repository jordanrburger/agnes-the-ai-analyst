"""Unit tests for the deploy-time exposure scan (`src/data_apps/deploy_check.py`, #1946).

`check_tree` is the pure core exercised here — a `Mapping[str, str]` in, a
`CheckReport` out, no filesystem/git involved. `check_git_ref`'s own
git-reading integration is covered separately at the bottom.
"""

from __future__ import annotations

import random
import re
import subprocess
import time

import pytest

from src.data_apps import deploy_check
from src.data_apps.deploy_check import check_git_ref, check_tree, skipped_report


def _rule_ids(report: dict) -> list[str]:
    return [f["rule_id"] for f in report["findings"]]


class TestCheckTreeShape:
    def test_empty_tree_passes(self):
        report = check_tree({})
        assert report["status"] == "pass"
        assert report["findings"] == []
        assert report["files_scanned"] == 0
        assert report["skipped"] is None
        assert set(report["rules_run"]) == {"DA001", "DA002", "DA003", "DA004", "DA005", "DA006"}

    def test_clean_file_passes(self):
        report = check_tree({"app.py": "print('hello')\n"})
        assert report["status"] == "pass"
        assert report["files_scanned"] == 1

    def test_a_finding_sets_warn_status(self):
        report = check_tree({"server/index.ts": "app.use(express.static(__dirname));\n"})
        assert report["status"] == "warn"
        assert report["findings"]

    def test_finding_shape(self):
        report = check_tree({"server/index.ts": "app.use(express.static(__dirname));\n"})
        finding = report["findings"][0]
        assert finding["rule_id"] == "DA001"
        assert finding["severity"] == "warn"
        assert finding["file"] == "server/index.ts"
        assert finding["line"] == 1
        assert "express.static" in finding["snippet"]
        assert finding["doc_url"].startswith("/docs/")

    def test_never_raises_on_bad_input(self):
        # `files` isn't even a mapping — `check_tree` degrades to a skipped
        # report rather than propagating.
        report = check_tree(None)  # type: ignore[arg-type]
        assert report["status"] == "skipped"
        assert report["skipped"] == "internal_error"

    def test_one_rule_failing_does_not_stop_the_others(self, monkeypatch):
        def _boom(path, lines):
            raise RuntimeError("boom")

        monkeypatch.setattr(deploy_check, "_check_da001", _boom)
        report = check_tree({"server/index.ts": "res.json(process.env);\n"})
        # DA001 raised and was swallowed; DA004 still ran and fired.
        assert "DA004" in _rule_ids(report)


class TestSkippedReport:
    def test_shape(self):
        report = skipped_report("external_repo")
        assert report == {
            "status": "skipped",
            "findings": [],
            "rules_run": [],
            "files_scanned": 0,
            "skipped": "external_repo",
        }


class TestWalkSkips:
    @pytest.mark.parametrize(
        "path",
        [
            "node_modules/left-pad/index.js",
            "packages/app/node_modules/left-pad/index.js",
            "dist/index.js",
            "server/dist/index.js",
            "build/main.py",
            "vendor/build/x.py",
        ],
    )
    def test_skip_directories(self, path):
        report = check_tree({path: "app.use(express.static(__dirname));\n"})
        assert report["files_scanned"] == 0
        assert report["findings"] == []

    def test_skip_minified_js(self):
        report = check_tree({"bundle.min.js": "app.use(express.static(__dirname));"})
        assert report["files_scanned"] == 0

    def test_skip_package_lock(self):
        report = check_tree({"package-lock.json": '{"AGNES_TOKEN": "res.json("}'})
        assert report["files_scanned"] == 0

    def test_skip_oversized_file(self):
        huge = "x" * (256 * 1024 + 1)
        report = check_tree({"server/index.ts": huge})
        assert report["files_scanned"] == 0

    def test_file_at_the_cap_is_scanned(self):
        content = "app.use(express.static('public'));\n" + " " * (200 * 1024)
        report = check_tree({"server/index.ts": content})
        assert report["files_scanned"] == 1


class TestDA001NodeStaticRoot:
    def test_bare_dirname_warns(self):
        report = check_tree({"server/index.ts": "app.use(express.static(__dirname));\n"})
        assert _rule_ids(report) == ["DA001"]

    def test_process_cwd_warns(self):
        report = check_tree({"server/index.ts": "app.use(express.static(process.cwd()));\n"})
        assert _rule_ids(report) == ["DA001"]

    @pytest.mark.parametrize("literal", [".", "/", "/app", ".."])
    def test_bare_root_marker_literals_warn(self, literal):
        report = check_tree({"server/index.ts": f'app.use(express.static("{literal}"));\n'})
        assert _rule_ids(report) == ["DA001"]

    def test_scaffold_shape_passes(self):
        """The CRITICAL false-positive constraint: the shipped scaffold's
        exact `path.resolve(__dirname, "..", "..", "dist")` indirection
        (src/_builtin_marketplace/plugins/data-app-builder/skills/agnes-data-apps-extras/scaffolds/nodejs-dashboard/server/index.ts)
        must not fire — it always serves `dist/`, never an ancestor's tree."""
        content = 'const distDir = path.resolve(__dirname, "..", "..", "dist");\napp.use(express.static(distDir));\n'
        report = check_tree({"server/index.ts": content})
        assert report["findings"] == []

    def test_inline_path_join_named_subdir_passes(self):
        report = check_tree({"server/index.ts": 'app.use(express.static(path.join(__dirname, "public")));\n'})
        assert report["findings"] == []

    def test_path_resolve_ending_in_dotdot_warns(self):
        # Goes up but never scopes down into a name — serves the parent
        # directory itself.
        report = check_tree({"server/index.ts": 'app.use(express.static(path.resolve(__dirname, "..")));\n'})
        assert _rule_ids(report) == ["DA001"]

    def test_plain_relative_name_passes(self):
        report = check_tree({"server/index.ts": 'app.use(express.static("public"));\n'})
        assert report["findings"] == []

    def test_serve_static_alias_recognized(self):
        report = check_tree({"server/index.ts": "app.use(serveStatic(__dirname));\n"})
        assert _rule_ids(report) == ["DA001"]

    def test_fastify_static_registration_flagged(self):
        report = check_tree({"server/index.ts": "fastify.register(fastifyStatic, { root: process.cwd() });\n"})
        assert _rule_ids(report) == ["DA001"]

    def test_only_applies_to_node_files(self):
        # Same suspicious text, but in a Python file — DA001 doesn't fire
        # (DA002 owns Python static-root exposure).
        report = check_tree({"app.py": "# app.use(express.static(__dirname));\n"})
        assert report["findings"] == []


class TestDA002PythonStaticRoot:
    @pytest.mark.parametrize("value", ['"."', "os.getcwd()", '"/app"', '".."'])
    def test_static_files_bad_values_warn(self, value):
        report = check_tree({"app.py": f"app.mount('/static', StaticFiles(directory={value}), name='static')\n"})
        assert _rule_ids(report) == ["DA002"]

    def test_static_files_scoped_subdir_passes(self):
        report = check_tree({"app.py": "app.mount('/static', StaticFiles(directory='dist'), name='static')\n"})
        assert report["findings"] == []

    def test_send_from_directory_bad_value_warns(self):
        report = check_tree({"app.py": "return send_from_directory('..', filename)\n"})
        assert _rule_ids(report) == ["DA002"]

    def test_static_folder_bare_path_parent_warns(self):
        report = check_tree({"app.py": "app.static_folder = Path(__file__).parent\n"})
        assert _rule_ids(report) == ["DA002"]

    def test_static_folder_scoped_passes(self):
        report = check_tree({"app.py": 'app.static_folder = Path(__file__).parent / "static"\n'})
        assert report["findings"] == []

    def test_only_applies_to_python_files(self):
        report = check_tree({"server/index.ts": "// StaticFiles(directory='.')\n"})
        assert report["findings"] == []


class TestDA003NginxRootAlias:
    def test_root_app_warns(self):
        report = check_tree({"keboola-config/nginx/sites/default.conf": "server {\n    root /app;\n}\n"})
        assert _rule_ids(report) == ["DA003"]

    def test_root_bare_slash_warns(self):
        report = check_tree({"keboola-config/nginx/sites/default.conf": "root /;\n"})
        assert _rule_ids(report) == ["DA003"]

    def test_root_single_segment_mount_warns(self):
        report = check_tree({"keboola-config/nginx/sites/default.conf": "root /srv;\n"})
        assert _rule_ids(report) == ["DA003"]

    def test_root_scoped_subdir_passes(self):
        report = check_tree({"keboola-config/nginx/sites/default.conf": "root /app/dist;\n"})
        assert report["findings"] == []

    def test_alias_bad_value_warns(self):
        report = check_tree({"keboola-config/nginx/sites/default.conf": "alias /app;\n"})
        assert _rule_ids(report) == ["DA003"]

    def test_autoindex_on_warns(self):
        report = check_tree({"keboola-config/nginx/sites/default.conf": "autoindex on;\n"})
        assert _rule_ids(report) == ["DA003"]

    def test_proxy_pass_only_config_passes(self):
        report = check_tree(
            {"keboola-config/nginx/sites/default.conf": "location / {\n    proxy_pass http://127.0.0.1:3000;\n}\n"}
        )
        assert report["findings"] == []

    def test_only_applies_to_nginx_conf_path(self):
        # Same "root /;" text, but not under keboola-config/nginx/ — ignored.
        report = check_tree({"notes/root.conf": "root /;\n"})
        assert report["findings"] == []


class TestDA004EnvSerialization:
    def test_js_res_json_process_env_warns(self):
        report = check_tree({"server/index.ts": "res.json(process.env);\n"})
        assert _rule_ids(report) == ["DA004"]

    def test_js_json_stringify_process_env_warns(self):
        report = check_tree({"server/index.ts": "console.log(JSON.stringify(process.env));\n"})
        assert _rule_ids(report) == ["DA004"]

    def test_js_spread_process_env_warns(self):
        report = check_tree({"server/index.ts": "res.json({ ...process.env, ok: true });\n"})
        assert _rule_ids(report) == ["DA004"]

    def test_python_return_dict_os_environ_warns(self):
        report = check_tree({"app.py": "return dict(os.environ)\n"})
        assert _rule_ids(report) == ["DA004"]

    def test_python_return_str_os_environ_warns(self):
        report = check_tree({"app.py": "return str(os.environ)\n"})
        assert _rule_ids(report) == ["DA004"]

    def test_python_jsonify_dict_os_environ_warns(self):
        report = check_tree({"app.py": "return jsonify(dict(os.environ))\n"})
        assert _rule_ids(report) == ["DA004"]

    def test_reading_a_single_env_var_passes(self):
        report = check_tree({"server/index.ts": "const port = process.env.PORT;\n"})
        assert report["findings"] == []


class TestDA005AgnesTokenEcho:
    def test_res_json_leak_warns(self):
        report = check_tree({"server/index.ts": "res.json({ token: AGNES_TOKEN });\n"})
        assert _rule_ids(report) == ["DA005"]

    def test_jsonify_leak_warns(self):
        report = check_tree({"app.py": "return jsonify(token=AGNES_TOKEN)\n"})
        assert _rule_ids(report) == ["DA005"]

    def test_python_bare_dict_return_leak_warns(self):
        report = check_tree({"app.py": "return {'token': AGNES_TOKEN}, 200\n"})
        assert _rule_ids(report) == ["DA005"]

    def test_js_bare_object_return_is_not_a_response_sink(self):
        """`return {...}` in JS/TS is an ordinary function return (Express
        answers via `res.*`, never `return`) — flagging it would misfire on
        any helper that happens to build an object containing the token,
        exactly like the scaffold's own `authHeaders()`."""
        report = check_tree({"server/agnesQuery.ts": "return { token: AGNES_TOKEN };\n"})
        assert report["findings"] == []

    def test_legit_outbound_authorization_header_passes(self):
        """The scaffold's server/agnesQuery.ts builds an OUTBOUND request
        header with AGNES_TOKEN — never a response sink — and must stay
        clean (tests/test_data_apps_scaffold.py pins AGNES_TOKEN's legitimate
        use there)."""
        content = 'return { "Content-Type": "application/json", Authorization: `Bearer ${AGNES_TOKEN}` };\n'
        report = check_tree({"server/agnesQuery.ts": content})
        assert report["findings"] == []

    def test_agnes_url_is_not_scanned(self):
        """Only the platform CREDENTIAL names are checked — AGNES_URL/
        AGNES_APP_ID/AGNES_APP_SLUG/AGNES_DATA_IDENTITY are not secrets and
        must never be flagged."""
        report = check_tree(
            {"server/index.ts": "res.json({ url: AGNES_URL, slug: AGNES_APP_SLUG, mode: AGNES_DATA_IDENTITY });\n"}
        )
        assert report["findings"] == []

    def test_viewer_secret_echo_warns(self):
        """The per-app assertion key is a credential too — echoing it lets
        anyone who can open the app forge viewer identities to it."""
        report = check_tree({"server/index.ts": "res.json({ k: process.env.AGNES_VIEWER_SECRET });\n"})
        assert _rule_ids(report) == ["DA005"]
        assert "AGNES_VIEWER_SECRET" in report["findings"][0]["message"]

    def test_viewer_token_echo_warns_by_env_name_and_by_header_name(self):
        """The per-request viewer data token arrives as a request header, so
        both the constant name and the header name (any casing) are sinks."""
        report = check_tree({"server/index.ts": "res.send(AGNES_VIEWER_TOKEN);\n"})
        assert _rule_ids(report) == ["DA005"]
        report = check_tree({"server/index.ts": 'res.json({ t: req.header("X-Agnes-Viewer-Token") });\n'})
        assert _rule_ids(report) == ["DA005"]
        report = check_tree({"server/index.ts": 'res.json({ t: req.headers["x-agnes-viewer-token"] });\n'})
        assert _rule_ids(report) == ["DA005"]

    def test_viewer_token_forwarded_outbound_is_not_a_sink(self):
        """Reading the header to FORWARD it (the scaffold's `viewerTokenFrom`)
        is the intended use and must stay clean."""
        report = check_tree({"server/agnesViewer.ts": 'return req.header("x-agnes-viewer-token") ?? undefined;\n'})
        assert report["findings"] == []

    def test_secret_names_argument_is_accepted_but_unused_in_v1(self):
        """v2 additivity: passing per-app secret names must not raise, and
        must not (yet) produce a finding for them."""
        report = check_tree({"server/index.ts": "res.json({ key: MY_APP_SECRET });\n"}, secret_names=["MY_APP_SECRET"])
        assert report["findings"] == []


class TestDA006DebugMode:
    def test_flask_debug_true_warns_info(self):
        report = check_tree({"app.py": "app.run(host='0.0.0.0', debug=True)\n"})
        assert report["findings"][0]["rule_id"] == "DA006"
        assert report["findings"][0]["severity"] == "info"

    def test_flask_debug_env_var_warns(self):
        report = check_tree({"app.py": "FLASK_DEBUG=1\n"})
        assert _rule_ids(report) == ["DA006"]

    def test_raw_error_object_response_warns(self):
        report = check_tree({"server/index.ts": "res.json(err);\n"})
        assert _rule_ids(report) == ["DA006"]

    def test_debug_false_passes(self):
        report = check_tree({"app.py": "app.run(host='0.0.0.0', debug=False)\n"})
        assert report["findings"] == []

    def test_a_warn_finding_and_an_info_finding_both_set_warn_status(self):
        """`status` is "warn" as soon as there's ANY finding — severity does
        not change the report-level status, only how a UI would style it."""
        report = check_tree({"app.py": "app.run(debug=True)\n"})
        assert report["status"] == "warn"


_N = 100_000


class TestDeployCheckPatternsStayLinear:
    """`check_tree` runs, via `deploy_data_app` (`app/api/data_apps.py`), on the ON THE
    EVENT LOOP for every file an app owner pushes before a deploy — `re` holds the GIL for
    a whole match, so one slow match stalls every request this process is serving
    (security playbook, section 5). There is a 256 KiB per-file cap but no per-line cap, so
    one huge line is exactly the shape a pushed file can take.

    Five patterns here were quadratic or cubic on a long run of whitespace: the fastify
    branch of DA001, `_DA002_STATIC_FOLDER_RE`, `_DA003_DIRECTIVE_RE`, the dynamic
    `const/let/var IDENT = ...` lookup DA001 does for a bare `express.static(IDENT)`
    argument, and the first `_DA006_PATTERNS` entry (`app.run(...debug=True)`).
    """

    def test_fastify_register_with_many_openers_stays_linear(self):
        # No opener's `[^)]*` window ever reaches a `)` or "static" on this hostile line
        # (15,000 reps of the 17-byte opener, a ~249 KiB line under the 256 KiB per-file
        # cap), so the old pattern rescanned to the end of it for every opener. A second,
        # ordinary line still gets a real finding -- proves the scan finished, rather than
        # silently swallowing an exception into the same empty-findings shape.
        content = "fastify.register(" * 15_000 + "\napp.use(express.static(__dirname));\n"
        started = time.monotonic()
        report = check_tree({"server/index.ts": content})
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert report["files_scanned"] == 1
        assert _rule_ids(report) == ["DA001"]

    def test_app_run_with_many_openers_stays_linear(self):
        # 30,000 reps of the 8-byte opener is a ~234 KiB hostile line, under the per-file
        # cap; a second, ordinary line still gets a real finding.
        content = "app.run(" * 30_000 + "\napp.run(host='0.0.0.0', debug=True)\n"
        started = time.monotonic()
        report = check_tree({"app.py": content})
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert report["files_scanned"] == 1
        assert "DA006" in _rule_ids(report)

    def test_static_folder_value_with_a_long_run_of_whitespace_stays_linear(self):
        # The lazy body and the `\s*` after it can both take a space, so every position of
        # the run was tried against every space left of it: quadratic.
        line = "app.static_folder = a" + " " * _N + "b"
        started = time.monotonic()
        report = check_tree({"app.py": line})
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert report["files_scanned"] == 1
        # The extracted value is the 100,000-character run itself, never one of the short
        # literal bad values -- correctly NOT flagged, not silently skipped.
        assert report["findings"] == []

    def test_nginx_directive_value_with_a_long_run_of_whitespace_stays_linear(self):
        line = "root a" + " " * _N + "b;"
        started = time.monotonic()
        report = check_tree({"keboola-config/nginx/sites/default.conf": line})
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert report["files_scanned"] == 1
        assert report["findings"] == []

    def test_dynamic_identifier_assignment_with_a_long_run_of_whitespace_stays_linear(self):
        content = "app.use(express.static(distDir));\n" + "const distDir = a" + " " * _N + "b;"
        started = time.monotonic()
        report = check_tree({"server/index.ts": content})
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert report["files_scanned"] == 1
        # Resolves to a huge, non-root-marker value -- a specifically-named "subdirectory"
        # as far as the classifier can tell, so correctly not flagged.
        assert report["findings"] == []


# ─────────────────────────────────────────────────────────────────────────────
# `_lazy_capture` replaces the `\s{0 or 1 more}(.+?)(;)?\s*$` tail three patterns shared:
# DA002 (`\s*`, no `;?`), DA003 (`\s+`, with `;?`), and the dynamic DA001 identifier lookup
# (`\s*`, with `;?`). Proven once here against a generically-parametrized oracle; each call
# site's OWN head-matching glue gets its own, smaller test below.
# ─────────────────────────────────────────────────────────────────────────────


def _old_tail_pattern(*, semicolon: bool, min_ws: int) -> re.Pattern[str]:
    ws = r"\s+" if min_ws else r"\s*"
    tail = r"(.+?);?\s*$" if semicolon else r"(.+?)\s*$"
    return re.compile(ws + tail)


_TAIL_EDGE_CASES = [
    "",
    " ",
    "  ",
    "\t",
    "a",
    " a",
    "a ",
    " a ",
    "a;",
    ";",
    " ;",
    "  ;",
    "a;;",
    "a; ",
    "a ;",
    "a ; ",
    ";;",
    "; ",
    " ; ",
    "a;b",
    "a; b",
    "a b;",
    "a b ;",
    "\t;",
    "\t\t",
    " \t ",
    "a\t",
    "a\tb",
    "a\t;",
    "\xa0",
    "a\xa0",
    "a\xa0b",
    "a\xa0;",
    "\x1c",
    "a\x1c;",
]


class TestLazyCaptureMatchesTheOldTailPattern:
    """The shared replacement for the `\\s*(.+?)\\s*$` / `\\s+(.+?);?\\s*$` /
    `\\s*(.+?);?\\s*$` shapes: a fixed-cost walk to find the leading whitespace run and the
    last non-whitespace character, instead of a lazy body and a `\\s*` (and an optional
    `;?`) that can claim the same characters. The old pattern (parametrized the same three
    ways the module uses it) is the oracle."""

    @pytest.mark.parametrize("min_ws", [0, 1], ids=["star", "plus"])
    @pytest.mark.parametrize("semicolon", [False, True], ids=["no-semi", "semi"])
    def test_matches_the_old_pattern_on_edge_cases_and_seeded_strings(self, semicolon, min_ws):
        old = _old_tail_pattern(semicolon=semicolon, min_ws=min_ws)
        alphabet = [" ", " ", "\t", "a", "b", ";", "\xa0", "\x1c"]
        rng = random.Random(hash((semicolon, min_ws, "lazy-capture")) & 0xFFFF)
        fuzz = ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 16))) for _ in range(20_000)]

        matched = 0
        for case in _TAIL_EDGE_CASES + fuzz:
            m = old.match(case)
            expected = m.group(1) if m else None
            matched += expected is not None
            got = deploy_check._lazy_capture(case, semicolon=semicolon, min_ws=min_ws)
            assert got == expected, repr(case)
        assert matched > 5_000, "the fuzz alphabet stopped producing matches; the comparison proves little"

    def test_a_long_run_of_whitespace_stays_linear_and_exact(self):
        for semicolon, min_ws in ((False, 0), (True, 1), (True, 0)):
            body = "a" + " " * _N + "b"
            case = (" " if min_ws else "") + body  # min_ws=1 (\s+) needs a leading space

            started = time.monotonic()
            got = deploy_check._lazy_capture(case, semicolon=semicolon, min_ws=min_ws)
            elapsed = time.monotonic() - started
            assert elapsed < 2.0, f"semicolon={semicolon} min_ws={min_ws}: {elapsed:.1f}s"
            assert got == body


# ─────────────────────────────────────────────────────────────────────────────
# Per-site head-matching glue: does each rule locate "what comes before the value" the same
# way `.search`/`.match` on the FULL old pattern did, including the "value is empty / never
# matches" and (DA002 only, since it `.search`es instead of `.match`ing) "the marker occurs
# more than once on the line" edge cases.
# ─────────────────────────────────────────────────────────────────────────────


_DA002_OLD_RE = re.compile(r"app\.static_folder\s*=\s*(.+?)\s*$")

_DA002_EDGE_CASES = [
    "",
    "app.static_folder",
    "app.static_folder=",
    "app.static_folder = ",
    "app.static_folder=.",
    "app.static_folder = '.'",
    "app.static_folder=os.getcwd()",
    "app.static_folder = Path(__file__).parent",
    "x app.static_folder = 'dist'",
    "  app.static_folder=a",
    "app.static_folder\t=\ta",
    "app.static_folder =",
    "app.static_folder = a app.static_folder = b",
    "app.static_folder=a app.static_folder=",
    "app.static_folder=app.static_folder=a",
    "not_app.static_folder = a",
    "app.static_folder == a",
]


class TestStaticFolderValueReadsExactlyAsTheRegexDid:
    def test_matches_the_old_pattern(self):
        rng = random.Random(19460)
        alphabet = ["app.static_folder", "=", " ", " ", "\t", "a", ".", "'", '"', "\xa0"]
        fuzz = ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 20))) for _ in range(15_000)]

        matched = 0
        for line in _DA002_EDGE_CASES + fuzz:
            m = _DA002_OLD_RE.search(line)
            expected = m.group(1) if m else None
            matched += expected is not None
            got = deploy_check._first_lazy_capture(
                line, deploy_check._DA002_STATIC_FOLDER_HEAD_RE, semicolon=False, min_ws=0
            )
            assert got == expected, repr(line)
        assert matched > 500, "the fuzz alphabet stopped producing matches; the comparison proves little"


_DA003_OLD_RE = re.compile(r"^\s*(root|alias)\s+(.+?);?\s*$")

_DA003_EDGE_CASES = [
    "",
    "root",
    "root;",
    "root ",
    "root  ",
    "root ;",
    "root a",
    "root a;",
    "root a ;",
    "root a;;",
    "alias /app;",
    "  root /srv;",
    "\troot /srv;",
    "rootfoo /srv;",
    "root/srv;",
    "notroot /srv;",
    "root /a/b/c;",
]


class TestNginxDirectiveValueReadsExactlyAsTheRegexDid:
    def test_matches_the_old_pattern(self):
        rng = random.Random(19461)
        alphabet = ["root", "alias", " ", " ", "\t", "a", "/", ";", "\xa0"]
        fuzz = ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 20))) for _ in range(15_000)]

        matched = 0
        for line in _DA003_EDGE_CASES + fuzz:
            m = _DA003_OLD_RE.match(line)
            expected = m.group(2) if m else None
            matched += expected is not None
            head = deploy_check._DA003_DIRECTIVE_HEAD_RE.match(line)
            got = deploy_check._lazy_capture(line[head.end() :], semicolon=True, min_ws=1) if head else None
            assert got == expected, repr(line)
        assert matched > 500, "the fuzz alphabet stopped producing matches; the comparison proves little"


_DYN_IDENT = "distDir"
_DYN_OLD_RE = re.compile(r"^\s*(?:const|let|var)\s+" + re.escape(_DYN_IDENT) + r"\s*=\s*(.+?);?\s*$")
_DYN_HEAD_RE = re.compile(r"^\s*(?:const|let|var)\s+" + re.escape(_DYN_IDENT) + r"\s*=")

_DYN_EDGE_CASES = [
    "",
    "const distDir",
    "const distDir=",
    "const distDir = ",
    "const distDir = a",
    "let distDir=a;",
    "var distDir  =  a ;",
    "const distDir=a distDir=b",
    "const otherDir = a",
    "constdistDir = a",
    "const distDirX = a",
    "  const distDir = a",
    "\tconst distDir=a",
    "const distDir = path.resolve(__dirname, '..', 'dist');",
]


class TestDynamicIdentifierAssignmentReadsExactlyAsTheRegexDid:
    """`_resolve_same_file_identifier`'s per-identifier pattern, compiled with
    `re.escape(raw_arg)` and `.match`ed against every line of the file.

    Compared at the mechanism level (head match + `_lazy_capture`), not through
    `_resolve_same_file_identifier` itself: that function returns `raw_arg` UNCHANGED both
    when no line assigns it and when a line assigns it the value `raw_arg` again (the fuzz
    alphabet below produces `const distDir=distDir` by chance), so its return value alone
    cannot distinguish "no match" from "matched, coincidentally the same text"."""

    def test_matches_the_old_pattern(self):
        rng = random.Random(19462)

        def dyn_line() -> str:
            # A random soup over these tokens almost never lines up "const/let/var",
            # "distDir" and "=" in that order, so assemble a plausible assignment instead,
            # with pieces that sometimes break the match on purpose.
            pre = rng.choice(["", "  ", "\t", "x"])
            kw = rng.choice(["const", "let", "var", "constx", "cons"])
            ws1 = rng.choice([" ", "  ", "\t"])
            ident = rng.choice(["distDir", "distDir", "otherDir", "distDirX"])
            ws2 = rng.choice(["", " "])
            ws3 = rng.choice(["", " "])
            val = rng.choice(["a", "path.resolve(a, 'b')", "distDir", ""])
            tail = rng.choice(["", ";", ";;", " "])
            return f"{pre}{kw}{ws1}{ident}{ws2}={ws3}{val}{tail}"

        soup_alphabet = ["const", "let", "var", "distDir", "otherDir", "=", " ", "\t", "a", ";", "\xa0"]
        structured = [dyn_line() for _ in range(10_000)]
        soup = ["".join(rng.choice(soup_alphabet) for _ in range(rng.randint(0, 20))) for _ in range(5_000)]

        matched = 0
        for line in _DYN_EDGE_CASES + structured + soup:
            m = _DYN_OLD_RE.match(line)
            expected = m.group(1).strip() if m else None
            matched += expected is not None
            head = _DYN_HEAD_RE.match(line)
            value = deploy_check._lazy_capture(line[head.end() :], semicolon=True, min_ws=0) if head else None
            got = value.strip() if value is not None else None
            assert got == expected, repr(line)
        assert matched > 500, "the fuzz alphabet stopped producing matches; the comparison proves little"

    @pytest.mark.parametrize(
        ("line", "expected"),
        [
            ("const distDir = 'dist';", "'dist'"),
            ("const distDir = path.resolve(__dirname, '..', 'dist');", "path.resolve(__dirname, '..', 'dist')"),
            ("const otherDir = 'dist';", None),
            ("", None),
        ],
    )
    def test_resolve_same_file_identifier_still_returns_the_value_or_the_original_argument(self, line, expected):
        got = deploy_check._resolve_same_file_identifier(_DYN_IDENT, [line])
        assert got == (expected if expected is not None else _DYN_IDENT)


# ─────────────────────────────────────────────────────────────────────────────
# The two `opener[^)]*target` shapes: DA001's fastify branch and DA006's `app.run(...
# debug=True)`. Both are now monotone next-occurrence lookups (bisect over every
# occurrence of the target and of `)`) instead of a rescan per opener.
# ─────────────────────────────────────────────────────────────────────────────


_FASTIFY_OLD_RE = re.compile(r"fastify\.register\([^)]*static", re.IGNORECASE)

_FASTIFY_EDGE_CASES = [
    "",
    "fastify.register(",
    "fastify.register()",
    "fastify.register(static)",
    "fastify.register(x)static",
    "fastify.register(x)ystatic",
    "fastify.register(xstatic)",
    "fastify.register())static",
    "static fastify.register(",
    "fastify.register(fastifyStatic, { root: process.cwd() })",
    "FASTIFY.REGISTER(STATIC)",
    "FaStIfY.rEgIsTeR(x)StAtIc",
    "fastify.register(a)fastify.register(static)",
    "fastify.register()fastify.register(static)",
    "fastify.register(static)fastify.register()",
    "xfastify.register(static)",
    "fastify.register(a)b(c)static",
    "statİc fastify.register(x)statİc",
    "faſtify.register(ſtatic)",
    "fastİfy.register(x)static",
]


class TestFastifyStaticRegistrationReadsExactlyAsTheRegexDid:
    def test_matches_the_old_pattern(self):
        rng = random.Random(19463)
        alphabet = [
            "fastify.register(",
            "FASTIFY.REGISTER(",
            "static",
            "STATIC",
            "stat",
            "statİc",
            "ſtatic",
            ")",
            "(",
            "x",
            " ",
        ]
        fuzz = ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 6))) for _ in range(20_000)]

        matched = 0
        for line in _FASTIFY_EDGE_CASES + fuzz:
            expected = bool(_FASTIFY_OLD_RE.search(line))
            matched += expected
            assert deploy_check._fastify_static_registration(line) == expected, repr(line)
        assert matched > 1_000, "the fuzz alphabet stopped producing matches; the comparison proves little"

    def test_many_openers_that_never_reach_static_stays_linear(self):
        line = "fastify.register(" * _N
        started = time.monotonic()
        result = deploy_check._fastify_static_registration(line)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result is False


_DEBUG_OLD_RE = re.compile(r"app\.run\([^)]*\bdebug\s*=\s*True")

_DEBUG_EDGE_CASES = [
    "",
    "app.run(",
    "app.run()",
    "app.run(debug=True)",
    "app.run(x)debug=True",
    "app.run(x)ydebug=True",
    "app.run(xdebug=True)",
    "app.run())debug=True",
    "debug=True app.run(",
    "app.run(host='0.0.0.0', debug=True)",
    "app.run(debug = True)",
    "app.run(DEBUG=True)",
    "app.run(debug=true)",
    "app.run(a)app.run(debug=True)",
    "app.run()app.run(debug=True)",
    "app.run(debug=True)app.run()",
    "xapp.run(debug=True)",
    "app.run(a)b(c)debug=True",
    "app.run(adebug=True)",
    "app.run(debug=Truex)",
]


def _debug_line(rng: random.Random) -> str:
    """A plausible (and sometimes not-quite) `app.run(...)` call: a random soup almost
    never lines up "app.run(", "debug", "=" and "True" in order, so this assembles one from
    pieces, some of which break the match on purpose (wrong case, no opener, a `)` in the
    way, a non-"True" value)."""
    pre = rng.choice(["", "x", "  ", "app.run(", "debug=True) "])
    opener = rng.choice(["app.run(", "app.run(", "app.rum(", ""])
    mid1 = rng.choice(["", "a", "host='x', ", ")a"])
    key = rng.choice(["debug", "debug", "DEBUG", "Debug", "adebug"])
    ws1 = rng.choice(["", " ", "  "])
    ws2 = rng.choice(["", " "])
    val = rng.choice(["True", "True", "True", "true", "TRUE", "False", "Truex"])
    mid2 = rng.choice(["", ", x=1", ")x"])
    close = rng.choice([")", "", "))"])
    return f"{pre}{opener}{mid1}{key}{ws1}={ws2}{val}{mid2}{close}"


class TestDebugTrueCallReadsExactlyAsTheRegexDid:
    def test_matches_the_old_pattern(self):
        rng = random.Random(19464)
        structured = [_debug_line(rng) for _ in range(15_000)]
        soup_alphabet = ["app.run(", "debug", "=", "True", "true", "DEBUG", ")", "(", "x", " ", "\t"]
        soup = ["".join(rng.choice(soup_alphabet) for _ in range(rng.randint(0, 10))) for _ in range(5_000)]

        matched = 0
        for line in _DEBUG_EDGE_CASES + structured + soup:
            expected = bool(_DEBUG_OLD_RE.search(line))
            matched += expected
            assert deploy_check._debug_true_call(line) == expected, repr(line)
        assert matched > 500, "the fuzz alphabet stopped producing matches; the comparison proves little"

    def test_many_openers_that_never_reach_debug_true_stays_linear(self):
        line = "app.run(" * _N
        started = time.monotonic()
        result = deploy_check._debug_true_call(line)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result is False


class TestCheckGitRef:
    def test_scans_the_tree_at_a_resolved_sha(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        from src.data_apps.git_repos import init_app_repo, resolve_ref

        slug = "gitcheck"
        repo_dir = init_app_repo(slug)
        work = tmp_path / "work"
        subprocess.run(["git", "clone", str(repo_dir), str(work)], check=True, capture_output=True)
        (work / "server").mkdir()
        (work / "server" / "index.ts").write_text("app.use(express.static(__dirname));\n")
        subprocess.run(["git", "-C", str(work), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(work), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "c1"],
            check=True,
            capture_output=True,
        )
        subprocess.run(["git", "-C", str(work), "push", "origin", "HEAD:main"], check=True, capture_output=True)

        sha = resolve_ref(slug, "main")
        report = check_git_ref(slug, sha)
        assert report["status"] == "warn"
        assert report["findings"][0]["file"] == "server/index.ts"

    def test_invalid_slug_degrades_to_skipped_never_raises(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        report = check_git_ref("not a valid slug!", "deadbeef")
        assert report["status"] == "skipped"
        assert report["skipped"] == "read_error"
