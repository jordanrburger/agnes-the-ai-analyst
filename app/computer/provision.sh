#!/usr/bin/env bash
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive
SRC=/opt/agnes-computer
RUNNER=/opt/agnes-runner
export PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

apt-get update
apt-get install -y --no-install-recommends \
    ca-certificates curl git jq gnupg openssl sudo tini \
    xvfb openbox x11vnc websockify novnc x11-utils tint2 feh python3-pil xterm \
    fonts-liberation fonts-dejavu-core fonts-noto-color-emoji fonts-wqy-zenhei fontconfig

install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
    > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y --no-install-recommends \
    docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

if [[ ! -x /usr/local/bin/uv ]]; then
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
fi
export UV_PYTHON_INSTALL_DIR=/opt/uv-python
uv python install 3.13
install -d -m 0755 "$RUNNER"
uv venv --python 3.13 --seed --allow-existing "$RUNNER/.venv"
"$RUNNER/.venv/bin/python" -m pip --version
uv pip install --python "$RUNNER/.venv/bin/python" -r "$SRC/runner-requirements.txt"
COPILOT_CLI_EXTRACT_DIR=/opt/agnes-copilot "$RUNNER/.venv/bin/python" -m copilot download-runtime
ln -sf "$(find /opt/agnes-copilot/prebuilds -name copilot-runtime -type f)" /opt/agnes-copilot/copilot-runtime
chmod -R a+rX /opt/agnes-copilot
chmod -R a+rX "$RUNNER" /opt/uv-python

if ! command -v node >/dev/null 2>&1 || [[ "$(node -p 'process.versions.node.split(".")[0]')" != "22" ]]; then
    curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
    apt-get install -y --no-install-recommends nodejs
fi
npm install -g @anthropic-ai/claude-code@2.1.286 @playwright/mcp@0.0.83

install -d -m 0755 "$PLAYWRIGHT_BROWSERS_PATH"
(cd "$(npm root -g)/@playwright/mcp" && npx --no-install playwright install --with-deps chromium)
chmod -R a+rX "$PLAYWRIGHT_BROWSERS_PATH"

install -d -m 0755 /usr/local/lib/agnes-vault-extension
install -m 0644 "$SRC"/vault-extension/manifest.json "$SRC"/vault-extension/background.js \
    "$SRC"/vault-extension/content.js "$SRC"/vault-extension/recorder.js "$SRC"/vault-extension/store.js \
    /usr/local/lib/agnes-vault-extension/

install -d -m 0755 /etc/cloud/cloud.cfg.d
printf 'users: []\n' > /etc/cloud/cloud.cfg.d/90-agnes-computer.cfg

install -d -m 0755 /etc/profile.d
cat > /etc/profile.d/agnes-computer.sh <<'PROFILE'
export PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
export PATH=/opt/agnes-runner/.venv/bin:$PATH
PROFILE

if ! id agent >/dev/null 2>&1; then
    existing="$(getent passwd 1000 | cut -d: -f1 || true)"
    if [[ -n "$existing" ]]; then
        usermod -l agent -d /home/agent -m -s /bin/bash -G docker "$existing"
        groupmod -n agent "$(id -gn agent)"
    else
        useradd --uid 1000 --create-home --home-dir /home/agent --shell /bin/bash --groups docker agent
    fi
fi
usermod -aG docker agent
printf 'agent ALL=(ALL) NOPASSWD:ALL\n' > /etc/sudoers.d/agnes-agent
chmod 0440 /etc/sudoers.d/agnes-agent
visudo -cf /etc/sudoers.d/agnes-agent
chown -R agent: /home/agent
chown -R agent:agent "$RUNNER"
install -d -o agent -g agent -m 0755 /work

chmod 0755 "$SRC"/desktop.sh "$SRC"/firstboot.sh "$SRC"/computer-agent.py "$SRC"/owner-browser.py "$SRC"/wallpaper.py \
    "$SRC"/launch.sh "$SRC"/provision.sh
install -m 0644 "$SRC/agnes-computer-firstboot.service" /etc/systemd/system/agnes-computer-firstboot.service
install -m 0644 "$SRC/agnes-computer-agent.service" /etc/systemd/system/agnes-computer-agent.service
install -d -m 0700 /etc/agnes-computer
systemctl daemon-reload
systemctl enable docker.service agnes-computer-firstboot.service agnes-computer-agent.service

apt-get clean
rm -rf /var/lib/apt/lists/*
