#!/usr/bin/env bash
# install-vdi.sh - install the VDI side into ~/clj and start the supervised
# systemd user service. Run this ON THE VDI (inside the X session).
# Idempotent: safe to re-run.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/clj"

mkdir -p "$DEST" "$DEST/packs" "$HOME/clj_logs" "$HOME/workspace" \
         "$HOME/.config/systemd/user"
cp "$SRC/vdi/clj_agent.py"  "$DEST/clj_agent.py"
cp "$SRC/vdi/clj_policy.py" "$DEST/clj_policy.py"
cp "$SRC/vdi/run_agent.sh"  "$DEST/run_agent.sh"
cp "$SRC/agent-docs/AGENTS.md" "$DEST/AGENTS.md"
chmod +x "$DEST/run_agent.sh"
cp "$SRC/vdi/clj-agent.service" "$HOME/.config/systemd/user/clj-agent.service"

systemctl --user daemon-reload
systemctl --user enable --now clj-agent.service
sleep 2
if systemctl --user is-active clj-agent.service >/dev/null; then
  echo "clj-agent running"
else
  echo "clj-agent did NOT start; check: journalctl --user -u clj-agent -n 50"
  exit 1
fi

# Optional: keep it running across logout / start before interactive login.
echo "Optional: 'sudo loginctl enable-linger $USER' to run it without a login."
