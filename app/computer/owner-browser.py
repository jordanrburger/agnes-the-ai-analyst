#!/usr/bin/env python3
import glob
import os
import shutil
import subprocess
import sys

HOME = "/home/agent"
DISPLAY = ":99"
EXTENSION_SOURCE = "/usr/local/lib/agnes-vault-extension"
EXTENSION_DIR = f"{HOME}/.agnes-owner-extension"
CONFIG_SOURCE = f"{HOME}/.agnes-owner-extension.json"
PROFILE = f"{HOME}/.agnes-browser/owner"
BROWSER_GLOBS = (
    "chromium-*/chrome-linux64/chrome",
    "chromium-*/chrome-linux-arm64/chrome",
    "chromium-*/chrome-linux/chrome",
)


def browser_path():
    root = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "/ms-playwright")
    for pattern in BROWSER_GLOBS:
        found = sorted(glob.glob(os.path.join(root, pattern)))
        if found:
            return found[-1]
    return None


def running():
    result = subprocess.run(
        ["pgrep", "-f", "--", f"--user-data-dir={PROFILE}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return result.returncode == 0


def main():
    proxy = sys.argv[1] if len(sys.argv) > 1 else ""
    executable = browser_path()
    if executable is None:
        print("no_browser", file=sys.stderr)
        return 2
    if not os.path.isfile(CONFIG_SOURCE) or not os.path.isfile(os.path.join(EXTENSION_SOURCE, "manifest.json")):
        print("no_extension_config", file=sys.stderr)
        return 3
    shutil.copytree(EXTENSION_SOURCE, EXTENSION_DIR, dirs_exist_ok=True)
    config = os.path.join(EXTENSION_DIR, "config.json")
    shutil.copyfile(CONFIG_SOURCE, config)
    os.chmod(config, 0o600)
    if running():
        return 0
    os.makedirs(PROFILE, exist_ok=True)
    args = [
        executable,
        f"--user-data-dir={PROFILE}",
        "--no-sandbox",
        f"--disable-extensions-except={EXTENSION_DIR}",
        f"--load-extension={EXTENSION_DIR}",
        "--no-first-run",
        "--no-default-browser-check",
        "--window-position=0,0",
        "--window-size=1280,768",
    ]
    if proxy:
        args.append(f"--proxy-server={proxy}")
    args.append("about:blank")
    subprocess.Popen(
        args,
        env=dict(os.environ, DISPLAY=DISPLAY, HOME=HOME),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
