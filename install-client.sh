#!/usr/bin/env bash
# install-client.sh - install the client side into ~/clj (macOS) and wire it
# into Claude Code and Codex so every session knows about the VDI bridge.
# Idempotent: safe to re-run.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/clj"

mkdir -p "$DEST" "$DEST/packs"
cp "$SRC/client/clj.sh"        "$DEST/clj.sh"
cp "$SRC/client/clj_policy.py" "$DEST/clj_policy.py"
cp "$SRC/agent-docs/AGENTS.md" "$DEST/AGENTS.md"
chmod +x "$DEST/clj.sh"

# Claude Code: import the contract into the global memory (every session).
mkdir -p "$HOME/.claude"
if ! grep -q "$DEST/AGENTS.md" "$HOME/.claude/CLAUDE.md" 2>/dev/null; then
  {
    echo ""
    echo "## Remote VDI (clipboard bridge)"
    echo "To run read-only commands on the VDI use \`$DEST/clj.sh '<cmd>'\`. Full contract:"
    echo "@$DEST/AGENTS.md"
  } >> "$HOME/.claude/CLAUDE.md"
  echo "wired Claude Code: $HOME/.claude/CLAUDE.md"
fi

# Codex: point the global AGENTS.md at the canonical contract (single source).
mkdir -p "$HOME/.codex"
ln -sf "$DEST/AGENTS.md" "$HOME/.codex/AGENTS.md"
echo "wired Codex: $HOME/.codex/AGENTS.md -> $DEST/AGENTS.md"

echo "Client installed to $DEST"
echo "Test (with a Citrix/RDP session open): $DEST/clj.sh 'hostname'"
