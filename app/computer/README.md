# The agnes-computer image

The image every Agnes computer launches from: Ubuntu 24.04 with Docker CE inside, in which the
native chat runner (`app/chat/runner.py`) executes an owner's agents. It is built in the lab VM
(`scripts/dev/lab/`) and published as a local Incus image alias.

## What runs inside

| Piece | Where | Notes |
|---|---|---|
| `agent` user | uid 1000 at build time, group `docker`, `HOME=/home/agent` | `agnes-computer-firstboot.service` re-numbers it on every boot to the uid in the Incus instance key `user.agnes.uid` (absent or empty means 1000) and chowns `/home/agent`; it is ordered after `cloud-init.service` because `/etc/agnes-computer/env` (token, proxies) comes from cloud-init's `write_files`, and without that ordering a first boot could render `daemon.json` without proxies and start the desktop before the token exists |
| Docker CE | `docker.service` | `/etc/docker/daemon.json` `proxies` are rendered at boot from `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY` in `/etc/agnes-computer/env` |
| Runner venv | `/opt/agnes-runner/.venv` | Python 3.13 managed by `uv` (in `/opt/uv-python`), packages from `runner-requirements.txt`, which repeats the pins of the chat sandbox Dockerfile (`tests/test_computer_image_contract.py` guards the match) |
| Runner venv ownership | `/opt/agnes-runner` | agent-owned and seeded with pip, because the chat runner installs the agnes wheel into it with `python -m pip` as `agent`; first boot re-owns it with the uid |
| Node 22 | `/usr/bin/node` | with `@anthropic-ai/claude-code@2.1.286` and `@playwright/mcp@0.0.83` installed globally |
| Chromium | `/ms-playwright` | Chrome for Testing from `playwright install --with-deps chromium`, world-readable; it is not started here, the browser desk plan wires it |
| Saved-logins filler | `/usr/local/lib/agnes-vault-extension` | the Chromium extension from `app/computer/vault-extension/`; the chat runner copies it into the agent's home with the computer's credential and loads it into the browser when the `computer_logins` switch is on (see [`docs/computers.md`](../../docs/computers.md#saved-logins)) |
| Desktop | `agnes-computer-agent.service` runs `desktop.sh` | Xvfb `:99`, openbox, the wallpaper, a `tint2` panel (window list and clock, and the Browser and Terminal entries when `/etc/agnes-computer/launcher` exists; config `tint2rc`), x11vnc on 127.0.0.1:5900, websockify + noVNC on 0.0.0.0:6080 behind basic auth `agnes:<COMPUTER_ACCESS_TOKEN>` |
| Wallpaper | `wallpaper.py`, `feh` | `desktop.sh` renders `/run/agnes-computer/wallpaper.png` once per desktop start with the system Python and Pillow (`python3-pil`): a monitor glyph, `<brand> Computer` and one line saying nothing is open. The brand is the first line of `/etc/agnes-computer/brand`, which Agnes writes from `instance.brand` when it creates or resets a computer; without the file the title is `Computer`. Characters outside Latin are drawn with the first installed font that has them, found with `fc-list` (`fonts-wqy-zenhei` covers Chinese and Japanese); a character no loadable font has, such as an emoji, is left out. `feh` sets it on every display that exists when the render finishes (`:99`, and an agent display a conversation opened while the computer was still starting) and on each agent display opened later. Letters that share a font are drawn as one run, so Pillow's raqm layout orders and joins right-to-left scripts |
| Panel entries | `launch.sh`, `xterm` | the panel's **Browser** and **Terminal** run `launch.sh browser` and `launch.sh terminal`. The panel is root, so `launch.sh` starts both as `agent` (`setpriv`, a fresh environment with `HOME=/home/agent`). Terminal is `xterm` with a login shell and the proxy variables of `/etc/agnes-computer/env`; the browser gets none of them, as on Take control. Browser is `owner-browser.py --saved`, which reuses the helper config and the proxy of the last Take control (`/home/agent/.agnes-owner-extension.json`, `/home/agent/.agnes-owner-browser-proxy`) and shows a message when there is none; a Take control with `computer_screens` off removes both files. Agnes writes `/etc/agnes-computer/launcher` when it creates or resets a computer while `computer_browser` is on; without the file `desktop.sh` runs the panel from a copy of `tint2rc` without the two entries |
| `computer-agent.py` | 127.0.0.1:8900 | `GET /health` returns `{"ok": <display answers and :6080 accepts connections>, "display": ":99", "docker": <docker info succeeds>}` |
| Screens for each agent | `computer-agent.py`, `owner-browser.py` | with the `computer_screens` switch the same service allocates up to eight extra displays `:100` to `:107` (`POST /screens`, `GET /screens`, `DELETE /screens/<key>?owner=`, loopback only), each with openbox, the same wallpaper (no panel, so an agent's browser keeps the whole 1280x800), x11vnc on `5901`-`5908` and websockify on `6081`-`6088`; `owner-browser.py` opens the owner's browser on `:99` with the helper extension (see [`docs/computers.md`](../../docs/computers.md#screens)) |

The desktop reads `COMPUTER_ACCESS_TOKEN` from `/etc/agnes-computer/env` (mode 0600). When the
file has none, `desktop.sh` generates one with `openssl rand -hex 32` and writes it there, so a
computer started without Agnes's own user-data still asks for a password. Agnes pre-writes that
file with its own token when it creates a computer.

`desktop.sh` runs Xvfb, openbox, x11vnc, websockify and the agent as children and exits non-zero
as soon as any of them dies, so `agnes-computer-agent.service` (`Restart=always`) brings the whole
desktop back. The wallpaper and the panel are decoration and never take the desktop down: they run in one
background subshell that `desktop.sh` does not wait on, started after the screen relay, with the render and `feh`
under `timeout`, and `tint2` in a loop that starts it again two seconds after it exits.
What the panel's entries start are children of `tint2`, so a browser or terminal that fails or exits is not a watched process either.
The panel reserves the bottom 32 pixels of `:99`, so openbox places windows in 1280x768 and
`owner-browser.py` opens the owner's browser at that size. The unit requires `agnes-computer-firstboot.service`, which refuses an invalid or
taken `user.agnes.uid` and fails the boot of the desktop instead of starting it with the wrong uid.
The image ships `/etc/cloud/cloud.cfg.d/90-agnes-computer.cfg` (`users: []`), so a computer
launched from it has no default `ubuntu` account.

## Filesystem contract

- `HOME=/home/agent`, owned by `agent` (mode 0750, re-asserted on every boot even over a fresh volume); `/work` is owned by `agent` too so session dirs mounted under it are enterable.
- `PATH` includes `/opt/agnes-runner/.venv/bin` (`/etc/profile.d/agnes-computer.sh`; a runner started by a service sets it explicitly).
- Session dirs live under `/work/<session id>` and arrive from a host share; they are not part of the image.
- `PLAYWRIGHT_BROWSERS_PATH=/ms-playwright`.

## Build

From the repository root, inside the lab VM:

```bash
limactl shell agnes-lab -- bash scripts/dev/lab/build-image.sh
limactl shell agnes-lab -- bash scripts/dev/lab/build-image.sh --container
```

The first build takes 15 to 25 minutes. The script starts an `agnes-computer-build` instance
from `images:ubuntu/24.04/cloud` with `app/computer/cloud-init.yaml` as user-data, waits for
`cloud-init status --wait`, stops it, publishes it as `agnes-computer/<version>` (the container
flavour as `agnes-computer/<version>/container`) and deletes the build instance. When creating
the build instance fails, it deletes the base image Incus keeps from an earlier download (an
image Incus marks as cached, with no alias, of the flavour's type and with the source alias
`ubuntu/24.04/cloud`), which a cut-off download or a reboot can leave broken, and tries once
more. `build-image.sh --clean` (add `--container` for that flavour) does only that cleanup, plus
any leftover `agnes-computer-build` or `agnes-computer-build-c` instance, and builds nothing.
`cloud-init.yaml`
embeds the other files in this directory verbatim; the contract test fails when they drift, so
edit the file and re-embed it rather than the YAML alone.

The alias version must equal what the app reports as `APP_VERSION`; `computers.image` overrides
which alias a computer launches from.

The container flavour builds and boots, but Docker does not work inside it yet (`runc` fails with
`open sysctl net.ipv4.ip_unprivileged_port_start ... permission denied`); use the VM flavour.

Check the result with `sudo incus image list agnes-computer`.

## The browser helper in a real Chromium, without Incus

`scripts/dev/lab/computer-browser-e2e.py` loads `vault-extension/` into a real Chromium (Playwright,
the new headless mode) and drives it against a local Agnes started with the `verify-agnes-app` skill.
It serves a test site over https on `login.localhost` and `elsewhere.localhost` with a throwaway
certificate. Only the guest is missing: the computer is a row marked running, and the helper's
`config.json` is written the way `app/chat/runner.py` (agent browser) and `src/computers/screens.py`
(owner browser) write it. Run it with the server's environment (`DATABASE_URL`, `AGNES_VAULT_KEY`,
`TESTING=1`, `CONFIG_DIR`, `DATA_DIR`) and the `computers`, `computer_browser`, `computer_logins` and
`computer_teach` switches on:

```bash
python scripts/dev/lab/computer-browser-e2e.py --agnes http://127.0.0.1:9100 --out /tmp/evidence
```

It uses Playwright's own Chromium; `--chromium <path>` picks another one, such as `/opt/pw-browsers/chromium` in a cloud session. Browser profiles and the copied helper are deleted after the run; only the screenshots in `--out` stay. A run removes the computers of earlier runs with their saved logins and credential, as removing a computer does.

It checks:
- a saved login typed into a sign-in form through `POST .../logins/fill` with a chat session's
  credential, the answer naming the fields and no value;
- the refusals `form_posts_elsewhere` and `origin_mismatch`, with nothing typed;
- a task taught from real clicks and typing: Take control, the recorded steps, no password in them,
  the draft skill, Hand back, and the replay passing every step and leaving the page in the taught
  state.

With `computer_screens` on, it runs an owner browser and an agent browser, as C6 does. It then also
checks that Hand back captures the owner's cookies and local storage for the site, and that the
agent's browser opens the site already signed in. It deletes the computers it made in earlier runs
and refuses an owner with another default computer, so run it against a disposable instance.

What it cannot check without Incus: the guest image and its provisioning, the screens service
(`computer-agent.py`, Xvfb, noVNC) and the relay, `owner-browser.py` starting the owner's browser on
Take control, the runner writing the helper's settings into the guest, Playwright MCP inside the
guest and its allowed-origins rule, and the `computer_fill_login` MCP tool calling the same REST route
from a real conversation.

## Recovering a hung incus

`incus launch` has hung with no output in the lab, so the build uses `incus init` and `incus
start` with explicit waits. When an `incus` command hangs, restart the daemon and run it again:

```bash
sudo systemctl restart incus
```
