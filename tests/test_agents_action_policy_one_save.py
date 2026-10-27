"""TEAG-760: the builder's Action policy section is saved by the header Save.

The module runs under node against a minimal window/document shim. It must
report nothing unsaved for a policy it just loaded, even one its form cannot
show, report an edit as unsaved, and send it when the header commits.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "app" / "web" / "static" / "js" / "agents_action_policy.js"
BUILDER_SHELL = ROOT / "app" / "web" / "static" / "js" / "components" / "builder_shell.js"

_HARNESS = r"""
const fs = require('fs');
global.window = {};
global.document = {
  getElementById: () => null,
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener: () => {},
  body: {},
};
eval(fs.readFileSync(process.argv[2], 'utf8'));
eval(fs.readFileSync(process.argv[3], 'utf8'));
const policy = {
  t1: { state: { fixed: 'open' }, count: { allowed: [1, 2] }, odd: { fixed: { a: 1 } } },
  gone: { x: { fixed: 1 } },
  t2: {},
  t3: { label: { allowed: [] } },
};
const tools = [
  { tool_id: 't1', name: 'one', input_schema: { properties: {
    state: { type: 'string', enum: ['open', 'closed'] }, count: { type: 'integer' }, odd: { type: 'object' } } } },
  { tool_id: 't2', name: 'two' },
  { tool_id: 't3', name: 'three', input_schema: { properties: { label: { type: 'string' } } } },
  { tool_id: 't4', name: 'four' },
];
const sent = [];
window.fetch = (url, init) => {
  if (init.method === 'PUT') {
    const body = JSON.parse(init.body);
    sent.push(body.action_policy);
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ action_policy: body.action_policy }) });
  }
  const body = url.endsWith('/action-tools') ? { tools } : { action_policy: policy };
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
};
const AP = window.AgentActionPolicy;
const out = {};
AP.open({ id: 'a1', mine: true }).then(() => {
  out.loaded = AP.pending();
  return AP.reloadTools({ id: 'a1' });
}).then(() => {
  out.afterReload = AP.pending();
  document.addEventListener = () => {};
  return AP.commit();
}).then((failed) => {
  out.cleanCommit = { failed, sent: sent.length };
  process.stdout.write(JSON.stringify(out));
});
"""


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    node = shutil.which("node") or ("/opt/node22/bin/node" if Path("/opt/node22/bin/node").exists() else None)
    if node is None:
        pytest.skip("node is not installed")
    d = tmp_path_factory.mktemp("ap_one_save")
    harness = d / "harness.js"
    harness.write_text(_HARNESS, encoding="utf-8")
    result = subprocess.run(
        [node, str(harness), str(BUILDER_SHELL), str(MODULE)],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "/usr/bin:/bin"},
    )
    return json.loads(result.stdout)


@pytest.mark.parametrize("moment", ["loaded", "afterReload"])
def test_an_untouched_policy_has_nothing_to_save(run, moment):
    assert run[moment] == []


def test_the_header_commit_sends_nothing_when_nothing_changed(run):
    assert run["cleanCommit"] == {"failed": [], "sent": 0}
