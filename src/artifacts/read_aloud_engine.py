from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MODEL_REVISION = "2921b8821772b0bd10a04456863d21abf9d2f283"
MODEL_FILES: dict[str, tuple[int, str]] = {
    "backbone-ptq.gguf": (663150624, "66fceb6d73a8c30bde80249e4112bb308380ab7f3384fa11c8e4048115e4ceec"),
    "zac-keep2.gguf": (452325440, "834e5b70b88294afc3c702a478487e0664dcc6b574c16fc6167d72444aabeafd"),
}
DEFAULT_MODEL_URL = "https://huggingface.co/Zyphra/ZONOS3-Mini/resolve/{revision}/gguf/{file}"
SERVER_BINARY = "zonos3-server"
SERVER_START_S = 180
SYNTH_TIMEOUT_S = 900
LOCK_WAIT_S = 30
LANGUAGE_CODES = {"en": "en_us"}


class EngineUnavailable(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class EngineConfig:
    model_url: str
    cpu_threads: int
    download_deadline_s: int


def engine_config() -> EngineConfig:
    from app.instance_config import get_value

    url = str(get_value("artifacts", "read_aloud", "model_url", default=None) or DEFAULT_MODEL_URL).strip()
    if "{file}" not in url or not url.startswith(("https://", "http://")):
        url = DEFAULT_MODEL_URL
    try:
        threads = int(get_value("artifacts", "read_aloud", "cpu_threads", default=2))
    except (TypeError, ValueError):
        threads = 2
    try:
        deadline = int(get_value("artifacts", "read_aloud", "download_deadline_s", default=1800))
    except (TypeError, ValueError):
        deadline = 1800
    return EngineConfig(
        model_url=url, cpu_threads=min(max(threads, 1), 16), download_deadline_s=min(max(deadline, 60), 7200)
    )


def _root() -> Path:
    from app.utils import get_data_dir

    return get_data_dir() / "read_aloud"


def models_dir() -> Path:
    return _root() / "models" / MODEL_REVISION


def server_binary() -> str | None:
    found = shutil.which(SERVER_BINARY)
    if found:
        return found
    for candidate in ("/usr/local/bin/zonos3-server", "/opt/zonos3/zonos3-server"):
        if os.access(candidate, os.X_OK):
            return candidate
    return None


def available() -> bool:
    return server_binary() is not None


@contextmanager
def _file_lock(path: Path, wait_s: float) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as handle:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                if time.monotonic() >= deadline:
                    raise EngineUnavailable("read_aloud_busy", "The voice model is being prepared elsewhere.") from exc
                time.sleep(0.5)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _verified(path: Path, size: int, digest: str) -> bool:
    marker = path.with_name(path.name + ".sha256")
    if not path.is_file() or path.stat().st_size != size:
        return False
    if marker.is_file() and marker.read_text().strip() == digest:
        return True
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            sha.update(block)
    if sha.hexdigest() != digest:
        return False
    marker.write_text(digest)
    return True


def _download(url: str, target: Path, size: int, digest: str, deadline: float) -> None:
    partial = target.with_name(target.name + ".part")
    sha = hashlib.sha256()
    received = 0
    request = urllib.request.Request(url, headers={"User-Agent": "agnes-read-aloud"})
    with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as handle:
        while True:
            if time.monotonic() > deadline:
                raise EngineUnavailable("read_aloud_model_unavailable", "Downloading the voice model took too long.")
            block = response.read(1 << 20)
            if not block:
                break
            received += len(block)
            if received > size:
                raise EngineUnavailable(
                    "read_aloud_model_unavailable", "The voice model download is larger than expected."
                )
            sha.update(block)
            handle.write(block)
    if received != size or sha.hexdigest() != digest:
        partial.unlink(missing_ok=True)
        raise EngineUnavailable("read_aloud_model_unavailable", "The voice model download did not match its checksum.")
    partial.replace(target)
    target.with_name(target.name + ".sha256").write_text(digest)


def ensure_models(config: EngineConfig | None = None) -> Path:
    config = config or engine_config()
    folder = models_dir()
    if all(_verified(folder / name, size, digest) for name, (size, digest) in MODEL_FILES.items()):
        return folder
    deadline = time.monotonic() + config.download_deadline_s
    with _file_lock(folder.parent / f"{MODEL_REVISION}.lock", LOCK_WAIT_S):
        folder.mkdir(parents=True, exist_ok=True)
        for name, (size, digest) in MODEL_FILES.items():
            target = folder / name
            if _verified(target, size, digest):
                continue
            url = config.model_url.replace("{revision}", MODEL_REVISION).replace("{file}", name)
            try:
                _download(url, target, size, digest, deadline)
            except EngineUnavailable:
                raise
            except (OSError, urllib.error.URLError) as exc:
                logger.warning("read-aloud model %s could not be fetched: %s", name, exc)
                raise EngineUnavailable(
                    "read_aloud_model_unavailable", "The voice model could not be downloaded."
                ) from exc
    return folder


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _limit_cpu(threads: int) -> Any:
    def apply() -> None:
        os.nice(15)
        getaffinity = getattr(os, "sched_getaffinity", None)
        setaffinity = getattr(os, "sched_setaffinity", None)
        if getaffinity is not None and setaffinity is not None:
            cpus = sorted(getaffinity(0))
            setaffinity(0, set(cpus[-threads:]))

    return apply


_LOG_SIGNAL = re.compile(r"error|fail|abort|illegal|killed|exception|fatal|warn|backend|cpu|thread", re.IGNORECASE)


def log_tail(limit: int = 600) -> str:
    path = _root() / "engine.log"
    try:
        with path.open("rb") as handle:
            handle.seek(max(0, path.stat().st_size - 20_000))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return ""
    picked = [line.strip() for line in lines if _LOG_SIGNAL.search(line)]
    return " | ".join(picked)[-limit:]


class Engine:
    def __init__(self, process: subprocess.Popen, port: int) -> None:
        self._process = process
        self._base = f"http://127.0.0.1:{port}"

    def _failure(self, code: str, message: str) -> EngineUnavailable:
        state = "running" if self._process.poll() is None else f"exited with {self._process.returncode}"
        tail = log_tail()
        return EngineUnavailable(code, f"{message} The engine {state}." + (f" Log: {tail}" if tail else ""))

    def synthesize(self, text: str, language: str, reference_codes: list[list[int]], seed: int = 7) -> bytes:
        body = {
            "text": text,
            "language": LANGUAGE_CODES.get(language, language),
            "stream": False,
            "format": "wav",
            "seed": seed,
            "speaker_reference_codes": reference_codes,
        }
        request = urllib.request.Request(
            self._base + "/v2/generate",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=SYNTH_TIMEOUT_S) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode("utf-8", "replace")
            raise self._failure("read_aloud_failed", f"The voice could not read this part: {detail}") from exc
        except (OSError, urllib.error.URLError) as exc:
            raise self._failure("read_aloud_failed", f"The voice engine stopped answering ({exc}).") from exc

    def _wait_ready(self) -> None:
        deadline = time.monotonic() + SERVER_START_S
        while time.monotonic() < deadline:
            if self._process.poll() is not None:
                raise self._failure("read_aloud_engine_failed", "The voice engine exited while starting.")
            try:
                with urllib.request.urlopen(self._base + "/v2/capabilities", timeout=5):
                    return
            except (OSError, urllib.error.URLError):
                time.sleep(1)
        raise self._failure("read_aloud_engine_failed", "The voice engine did not start in time.")

    def close(self) -> None:
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=10)


@contextmanager
def running_engine(config: EngineConfig | None = None) -> Iterator[Engine]:
    config = config or engine_config()
    binary = server_binary()
    if binary is None:
        raise EngineUnavailable("read_aloud_engine_missing", "This instance has no voice engine installed.")
    folder = ensure_models(config)
    port = _free_port()
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(_root()),
        "ZAC_THREADS": str(config.cpu_threads),
        "ZONOS3_FFMPEG": "/nonexistent",
    }
    log_path = _root() / "engine.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab") as log:
        process = subprocess.Popen(
            [
                binary,
                str(folder / "backbone-ptq.gguf"),
                "--cpu",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--batch",
                "1",
            ],
            stdout=log,
            stderr=log,
            env=env,
            cwd=str(folder),
            preexec_fn=_limit_cpu(config.cpu_threads),
        )
    engine = Engine(process, port)
    try:
        engine._wait_ready()
        yield engine
    finally:
        engine.close()
