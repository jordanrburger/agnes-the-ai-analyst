from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

WORKLET = Path(__file__).resolve().parents[2] / "app" / "web" / "static" / "js" / "voice_worklet.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const [path, rate, seconds, hz] = process.argv.slice(1).map((v, i) => (i ? Number(v) : v));
const frames = [];
let Processor = null;
const context = {
  sampleRate: rate,
  Math, Float32Array, Int16Array, Number,
  AudioWorkletProcessor: class { constructor() { this.port = { postMessage: (buf) => frames.push(buf) }; } },
  registerProcessor: (_name, cls) => { Processor = cls; },
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path, "utf8"), context);
const node = new Processor({ processorOptions: { targetRate: 16000 } });
const total = Math.round(rate * seconds);
for (let start = 0; start < total; start += 128) {
  const block = new Float32Array(Math.min(128, total - start));
  for (let i = 0; i < block.length; i += 1) block[i] = 0.5 * Math.sin((2 * Math.PI * hz * (start + i)) / rate);
  node.process([[block]]);
}
let crossings = 0;
let prev = 0;
let samples = 0;
let peak = 0;
for (const buf of frames) {
  for (const v of new Int16Array(buf)) {
    if (samples && (v >= 0) !== (prev >= 0)) crossings += 1;
    prev = v;
    samples += 1;
    peak = Math.max(peak, Math.abs(v));
  }
}
console.log(JSON.stringify({ sizes: [...new Set(frames.map((b) => b.byteLength))], count: frames.length, hz: crossings / 2 / (samples / 16000), peak }));
"""


def _run(rate: int, seconds: float = 1.0, hz: float = 440.0) -> dict:
    out = subprocess.run(
        ["node", "-e", HARNESS, str(WORKLET), str(rate), str(seconds), str(hz)],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return json.loads(out.stdout)


@pytest.mark.parametrize("rate", [44100, 48000])
def test_uplink_frames_are_100_ms_of_16k_pcm(rate):
    result = _run(rate)
    assert result["sizes"] == [3200]
    assert result["count"] == 10
    assert abs(result["hz"] - 440) < 5
    assert 15000 < result["peak"] < 17000
