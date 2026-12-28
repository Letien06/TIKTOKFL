#!/bin/bash
set -euo pipefail
test "$(id -u)" = 0
cd "$(dirname "$0")"
test -s fl.py || { echo 'Missing local fl.py. See README.md.' >&2; exit 1; }
umask 022
install -d -m 755 /opt/nhip
python3 -m venv /opt/nhip/env
/opt/nhip/env/bin/pip install --disable-pip-version-check --only-binary=:all: requests rich
/opt/nhip/env/bin/python -c 'import requests,rich'
install -m 644 app.py worker.py index.html fl.py /opt/nhip/
cat >/etc/systemd/system/nhip.service <<'UNIT'
[Unit]
Description=Nhip private scheduler
After=network-online.target
Wants=network-online.target
[Service]
DynamicUser=yes
StateDirectory=nhip
StateDirectoryMode=0700
WorkingDirectory=/var/lib/nhip
ExecStart=/opt/nhip/env/bin/python -B /opt/nhip/app.py
Environment=PYTHONUTF8=1
Restart=always
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
UMask=0077
MemoryMax=850M
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable nhip.service
systemctl restart nhip.service
sleep 2
if ! systemctl is-active --quiet nhip || ! curl -fsS --max-time 5 http://127.0.0.1:8765/api >/dev/null; then
 journalctl -u nhip -n 12 --no-pager
 exit 1
fi
echo 'OK - Mo http://127.0.0.1:8765 trong Chrome. Giu cua so nay khi xem web.'
read -r -p "Nhan Enter de dong ket noi xem web. Lich van chay tren VPS." || true
