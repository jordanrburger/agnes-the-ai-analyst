from __future__ import annotations

import os


def bench_env(name: str, default: str) -> str:
    return os.environ.get(name) or default


def default_base_url() -> str:
    return f"http://127.0.0.1:{bench_env('BENCH_AGNES_PORT', '8765')}"
