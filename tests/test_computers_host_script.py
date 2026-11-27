from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ops" / "agnes-computers-host.sh"
TOOLS = ("systemctl", "incus", "docker", "apt-get", "curl", "getent")


def _run(tmp_path: Path, instance_yaml: str | None) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    app = tmp_path / "app"
    app.mkdir()
    (app / ".env").write_text("AGNES_TAG=stable\n")
    state = tmp_path / "state"
    state.mkdir()
    if instance_yaml is not None:
        (state / "instance.yaml").write_text(instance_yaml)
    tools = tmp_path / "bin"
    tools.mkdir()
    calls = tmp_path / "calls"
    for tool in TOOLS:
        stub = tools / tool
        stub.write_text(f"#!/bin/sh\necho {tool} >> {calls}\n")
        stub.chmod(0o755)
    env = {
        **os.environ,
        "AGNES_APP_DIR": str(app),
        "STATE_DIR": str(state),
        "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
    }
    result = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=False)
    return result, app, calls


@pytest.mark.parametrize(
    "instance_yaml",
    ["features:\n  computers_enabled: false\n", "", None],
    ids=["computers-off", "empty-instance-file", "no-instance-file"],
)
def test_a_host_without_computers_on_is_left_alone(tmp_path, instance_yaml):
    result, app, calls = _run(tmp_path, instance_yaml)

    assert result.returncode == 0, result.stderr
    assert not calls.exists()
    assert (app / ".env").read_text() == "AGNES_TAG=stable\n"


BUILD_IMAGE = SCRIPT.parents[1] / "dev" / "lab" / "build-image.sh"
FAKE_INCUS = r"""#!/bin/sh
S=__STATE__
echo "$*" >> "$S/calls"
case "$1" in
  list) [ -z "$2" ] || echo RUNNING ;;
  info) [ -f "$S/instances/$2" ] ;;
  delete) rm -f "$S/instances/$3" ;;
  init)
    if [ -f "$S/images/$(cat "$S/broken")" ]; then
      echo "Error: Failed instance creation: Error inserting volume into database: UNIQUE constraint failed" >&2
      exit 1
    fi
    : > "$S/images/0ba5e0000001"
    touch "$S/base/0ba5e0000001" "$S/instances/$3" ;;
  exec) case "$*" in *"cloud-init status"*) echo "status: done" ;; esac ;;
  publish) echo "$4" > "$S/images/9e1b00000001" ;;
  query)
    sep="["
    for f in "$S"/images/*; do
      fp=${f##*/}
      aliases="[]"; [ -s "$f" ] && aliases='[{"name":"named"}]'
      if [ -f "$S/base/$fp" ]; then
        cached=true; source='{"alias":"ubuntu/24.04/cloud","protocol":"simplestreams"}'
      else
        cached=false; source=null
      fi
      printf '%s{"fingerprint":"%s","cached":%s,"aliases":%s,"type":"container","update_source":%s}' \
        "$sep" "$fp" "$cached" "$aliases" "$source"
      sep=","
    done
    echo "]" ;;
  image)
    case "$2 $3" in
      "delete "*)
        if [ -f "$S/images/$3" ]; then rm "$S/images/$3"; else rm $(grep -lx "$3" "$S"/images/*) 2>/dev/null; fi ;;
      "alias list")
        for f in "$S"/images/*; do
          while read -r a; do echo "$a,${f##*/},CONTAINER,"; done < "$f"
        done ;;
      "alias delete") for f in "$S"/images/*; do grep -vx "$4" "$f" > "$f.t"; mv "$f.t" "$f"; done ;;
      "alias rename") for f in "$S"/images/*; do sed "s#^$4\$#$5#" "$f" > "$f.t"; mv "$f.t" "$f"; done ;;
    esac ;;
  storage) exit 1 ;;
esac
"""


def test_a_build_on_a_broken_cached_base_image_downloads_the_base_again(tmp_path):
    state = tmp_path / "incus"
    for folder in ("images", "base", "instances"):
        (state / folder).mkdir(parents=True)
    (state / "broken").write_text("abfe016001e3\n")
    (state / "images" / "abfe016001e3").write_text("")
    (state / "base" / "abfe016001e3").write_text("")
    (state / "images" / "5a1e00000001").write_text("agnes-computer/2026.47.0/container\n")
    (state / "images" / "0e7a00000001").write_text("")
    tools = tmp_path / "bin"
    tools.mkdir()
    incus = tools / "incus"
    incus.write_text(FAKE_INCUS.replace("__STATE__", str(state)))
    incus.chmod(0o755)
    cloud_init = tmp_path / "cloud-init.yaml"
    cloud_init.write_text("#cloud-config\n")
    env = {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}

    result = subprocess.run(
        ["bash", str(BUILD_IMAGE), "--container", "--version=2026.48.0", f"--cloud-init={cloud_init}"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    images = {path.name: path.read_text() for path in (state / "images").iterdir()}
    assert "abfe016001e3" not in images
    assert images["5a1e00000001"] == "agnes-computer/2026.47.0/container\n"
    assert images["0e7a00000001"] == ""
    assert images["9e1b00000001"] == "agnes-computer/2026.48.0/container\n"
    assert not any(line.startswith("storage") for line in (state / "calls").read_text().splitlines())
