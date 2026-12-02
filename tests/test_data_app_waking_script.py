"""Execute the rendered holding page's own script to check polling/reload
behavior end to end, rather than trusting that the Jinja template's JS text
does what the surrounding Python comments say it does."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader


def test_rendered_waking_page_polls_and_reloads_on_ready():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to execute the holding page's polling script")
    templates = Path(__file__).parents[1] / "app/web/templates"
    url = "https://agnes.example.com/api/data-apps/s/readiness"
    html = (
        Environment(loader=FileSystemLoader(templates), autoescape=True)
        .get_template("data_app_waking.html")
        .render(readiness_url=url, start_grace_seconds=90, reachable_states=["running", "deploying"])
    )
    scripts = [s for s in re.findall(r"<script>(.*?)</script>", html, re.DOTALL) if "READINESS_URL" in s]
    assert len(scripts) == 1
    script = scripts[0]
    harness = """
const vm = require('node:vm');
const elements = {};
const calls = [];
let reloads = 0;
const context = {
  document: {getElementById: id => elements[id] ||= {textContent: '', hidden: true}},
  location: {reload: () => reloads++},
  AbortController, Date, window: {},
  setTimeout: (fn, ms) => { if (ms < 1000) fn(); return 1; }, clearTimeout: () => {},
  fetch: async (url, options) => {
    calls.push({url, credentials: options.credentials});
    return {ok: true, json: async () => ({ready: true, state: 'running'})};
  }
};
vm.runInNewContext(SCRIPT, context);
setImmediate(() => console.log(JSON.stringify({calls, reloads, elements})));
""".replace("SCRIPT", json.dumps(script))
    run = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=True, timeout=10)
    result = json.loads(run.stdout)
    assert result["calls"] == [{"url": url, "credentials": "include"}]
    assert result["reloads"] == 1
