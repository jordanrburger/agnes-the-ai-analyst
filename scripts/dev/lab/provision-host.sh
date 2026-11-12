#!/usr/bin/env bash
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ARCH="$(dpkg --print-architecture)"
case "$ARCH" in
  arm64) QEMU_PKG="qemu-system-arm qemu-efi-aarch64" ;;
  amd64) QEMU_PKG="qemu-system-x86 ovmf" ;;
  *) echo "unsupported architecture: $ARCH" >&2; exit 1 ;;
esac

sudo apt-get update -qq
sudo apt-get install -y -qq ca-certificates curl gnupg openssl btrfs-progs

if ! command -v docker >/dev/null 2>&1; then
  sudo install -m 0755 -d /etc/apt/keyrings
  sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  sudo chmod a+r /etc/apt/keyrings/docker.asc
  . /etc/os-release
  echo "deb [arch=$ARCH signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $VERSION_CODENAME stable" \
    | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
  sudo apt-get update -qq
  sudo apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi

sudo apt-get install -y -qq incus $QEMU_PKG
if [ "$ARCH" = arm64 ]; then
  sudo mkdir -p /usr/share/OVMF
  sudo cp -fL /usr/share/AAVMF/AAVMF_CODE.fd /usr/share/OVMF/OVMF_CODE.fd
  sudo cp -fL /usr/share/AAVMF/AAVMF_VARS.fd /usr/share/OVMF/OVMF_VARS.fd
  sudo cp -fL /usr/share/AAVMF/AAVMF_VARS.ms.fd /usr/share/OVMF/OVMF_VARS.ms.fd
fi
sudo systemctl enable --now incus.service incus.socket
sudo systemctl restart incus.service

if ! sudo incus network show incusbr0 >/dev/null 2>&1; then
  sudo incus admin init --preseed < "$HERE/incus-preseed.yaml"
fi

sudo tee /usr/local/sbin/agnes-lab-incus-forward >/dev/null <<'SCRIPT'
#!/bin/sh
set -e
uplink="$(ip -o route show default | awk '{print $5; exit}')"
[ -n "$uplink" ]
while iptables -D DOCKER-USER -i incusbr0 -j ACCEPT 2>/dev/null; do :; done
iptables -C DOCKER-USER -i incusbr0 -o "$uplink" -j ACCEPT 2>/dev/null || iptables -I DOCKER-USER -i incusbr0 -o "$uplink" -j ACCEPT
iptables -C DOCKER-USER -o incusbr0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null || iptables -I DOCKER-USER -o incusbr0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
while iptables -D DOCKER-USER -i incusbr0 -d 169.254.169.254 -j REJECT 2>/dev/null; do :; done
iptables -I DOCKER-USER -i incusbr0 -d 169.254.169.254 -j REJECT
SCRIPT
sudo chmod 0755 /usr/local/sbin/agnes-lab-incus-forward
sudo tee /etc/systemd/system/agnes-lab-incus-forward.service >/dev/null <<'UNIT'
[Unit]
Description=Let Incus instances reach the network past Docker's FORWARD policy, egress only
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/agnes-lab-incus-forward

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable agnes-lab-incus-forward.service
sudo systemctl restart agnes-lab-incus-forward.service

sudo usermod -aG docker,incus-admin "$USER"

if [ ! -x "$HOME/.local/bin/uv" ]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
