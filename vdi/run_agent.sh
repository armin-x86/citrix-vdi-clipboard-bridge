#!/usr/bin/env bash
# run_agent.sh - supervisor wrapper for the VDI agent.
# Waits for the xrdp X session to exist, attaches to it, then execs the agent.
# systemd restarts this on crash and when the session comes and goes.
set -u
cd "$HOME/clj" 2>/dev/null || exit 1

# Wait for an X display (the xrdp session appears when you connect).
while [ -z "${DISPLAY:-}" ]; do
  s="$(ls /tmp/.X11-unix/ 2>/dev/null | head -n1)"
  [ -n "$s" ] && { export DISPLAY=":${s#X}"; break; }
  sleep 3
done

# Locate an X authority cookie if one is not already in the environment.
if [ -z "${XAUTHORITY:-}" ]; then
  for f in "$HOME/.Xauthority" "/run/user/$(id -u)/gdm/Xauthority"; do
    [ -f "$f" ] && { export XAUTHORITY="$f"; break; }
  done
fi

echo "clj: attaching DISPLAY=$DISPLAY XAUTHORITY=${XAUTHORITY:-none}"
exec python3 "$HOME/clj/clj_agent.py"
