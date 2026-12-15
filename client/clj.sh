#!/usr/bin/env bash
# clj.sh - client side of the clipboard bridge to the Ubuntu VDI (macOS).
# Puts a header-tagged job on the clipboard, waits for the VDI agent's
# header-tagged result, prints the decoded output, and restores the
# clipboard to whatever it held before.
#
# Usage:
#   clj.sh 'kubectl get nodes'          # run a command string
#   clj.sh -f /path/to/script.sh        # run a whole script file
#   clj.sh --selftest                   # check this session can reach the clipboard
#   CLJ_TIMEOUT=300 clj.sh '...'        # override wait (default 180s)
#   CLJ_VERBOSE=1 clj.sh '...'          # print job/status lines on stderr
#   CLJ_LOCK_WAIT=200 clj.sh '...'      # max seconds to wait for the bridge lock
#
# Exit codes: the remote command's exit code is mirrored; 2 = no result /
# timeout; 3 = usage; 4 = could not acquire the bridge lock (another session is
# using it); 5 = this session cannot reach the system clipboard; 77 = refused
# locally because the command is not read-only.
#
# Concurrency: the clipboard is a single shared resource, so calls are serialized
# with a mkdir-based lock (portable; macOS has no flock). Two sessions can both
# use the bridge safely; they just take turns.
#
# Requires: bash, python3, and a clipboard (pbcopy/pbpaste) that syncs across
# the Citrix/RDP chain to the VDI. clj_policy.py must sit next to this script.

set -uo pipefail
TIMEOUT="${CLJ_TIMEOUT:-180}"
LOCKDIR="${TMPDIR:-/tmp}/clj.lock"
LOCK_WAIT="${CLJ_LOCK_WAIT:-200}"

release_lock() { [ -n "${CLJ_LOCKED:-}" ] && rm -rf "$LOCKDIR" 2>/dev/null; }
trap release_lock EXIT

acquire_lock() {
  local waited=0 holder
  until mkdir "$LOCKDIR" 2>/dev/null; do
    if [ -f "$LOCKDIR/pid" ]; then
      holder="$(cat "$LOCKDIR/pid" 2>/dev/null || true)"
      # reclaim a stale lock whose owner process is gone
      if [ -n "$holder" ] && ! kill -0 "$holder" 2>/dev/null; then
        rm -rf "$LOCKDIR" 2>/dev/null; continue
      fi
    fi
    sleep 1; waited=$((waited + 1))
    if [ "$waited" -ge "$LOCK_WAIT" ]; then
      echo "[clj] could not acquire the clipboard lock after ${LOCK_WAIT}s; another session is using the bridge" >&2
      exit 4
    fi
  done
  echo "$$" > "$LOCKDIR/pid"
  CLJ_LOCKED=1
}

# --selftest: does THIS shell/session reach the real system clipboard?
if [ "${1:-}" = "--selftest" ]; then
  command -v pbcopy >/dev/null 2>&1 && command -v pbpaste >/dev/null 2>&1 || {
    echo "FAIL: pbcopy/pbpaste not found in PATH" >&2; exit 5; }
  acquire_lock
  tok="clj-selftest-$$-${RANDOM}"
  before="$(pbpaste 2>/dev/null || true)"
  if ! printf '%s' "$tok" | pbcopy 2>/dev/null; then
    echo "FAIL: pbcopy failed; no pasteboard access in this session" >&2; exit 5
  fi
  got="$(pbpaste 2>/dev/null || true)"
  printf '%s' "$before" | pbcopy 2>/dev/null || true     # restore
  if [ "$got" = "$tok" ]; then
    echo "OK: system clipboard reachable from this session (host $(hostname))."
    echo "    If VDI commands still time out, confirm a Citrix/RDP session is open and the VDI agent is running."
    exit 0
  fi
  echo "FAIL: clipboard round-trip mismatch; this session cannot reach the system clipboard." >&2
  echo "      Wrote '$tok' but read back '$got'. Likely a sandboxed shell without pasteboard access." >&2
  exit 5
fi

if [ "${1:-}" = "-f" ]; then
  [ -r "${2:-}" ] || { echo "[clj] cannot read file: ${2:-}" >&2; exit 3; }
  CMD="$(cat "$2")"
elif [ "$#" -ge 1 ]; then
  CMD="$1"
else
  echo "usage: clj.sh 'command'   |   clj.sh -f script.sh   |   clj.sh --selftest" >&2
  exit 3
fi

HERE="$(cd "$(dirname "$0")" && pwd)"
if ! python3 "$HERE/clj_policy.py" "$CMD" 1>&2; then
  echo "[clj] REFUSED to send: this is not read-only. Modifying/annotating infra" >&2
  echo "[clj] must be delivered as a MANUAL command pack and run by the admin." >&2
  exit 77
fi

ID="$(date +%s)$$${RANDOM}"
B64CMD="$(printf '%s' "$CMD" | python3 -c 'import sys,base64;sys.stdout.write(base64.b64encode(sys.stdin.buffer.read()).decode())')"

acquire_lock                                          # serialize clipboard use

SNAP="$(pbpaste 2>/dev/null || true)"                 # borrow the clipboard
printf '#CLJOB1|%s|%s' "$ID" "$B64CMD" | pbcopy
[ -n "${CLJ_VERBOSE:-}" ] && echo "[clj] job $ID sent (${#CMD} chars), waiting up to ${TIMEOUT}s..." >&2

END=$(( $(date +%s) + TIMEOUT ))
RESULT=""
while [ "$(date +%s)" -lt "$END" ]; do
  CUR="$(pbpaste 2>/dev/null || true)"
  case "$CUR" in
    "#CLRES1|$ID|"*) RESULT="$CUR"; break ;;
  esac
  sleep 1
done

printf '%s' "$SNAP" | pbcopy                          # return the clipboard

if [ -z "$RESULT" ]; then
  echo "[clj] TIMEOUT: no result for job $ID (is a Citrix/RDP session open and the VDI agent running?)" >&2
  exit 2
fi

EXIT="$(printf '%s' "$RESULT" | cut -d'|' -f3)"
printf '%s' "$RESULT" | cut -d'|' -f4- | \
  python3 -c 'import sys,base64;sys.stdout.buffer.write(base64.b64decode(sys.stdin.read()))'
echo
[ -n "${CLJ_VERBOSE:-}" ] && echo "[clj] job $ID finished, remote exit=$EXIT" >&2
exit "${EXIT:-0}"
