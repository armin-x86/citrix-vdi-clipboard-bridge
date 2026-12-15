#!/usr/bin/env python3
# clj_agent.py - VDI side: a dumb, supervised, READ-ONLY-enforced executor.
# Watches the X11 clipboard; runs ONLY payloads tagged "#CLJOB1|" that also pass
# the read-only policy; ignores everything else (ordinary copies are untouched).
# Publishes the result back as "#CLRES1|". Logs every job to ~/clj_logs/.
import gi, base64, subprocess, os, datetime, sys
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, Gdk, GLib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clj_policy import is_readonly

JOB, RES = "#CLJOB1|", "#CLRES1|"
MAX_OUT = int(os.environ.get("CLJ_MAX_OUT", "60000"))   # bytes kept (head+tail)
TIMEOUT = int(os.environ.get("CLJ_TIMEOUT", "150"))     # per-command seconds
LOGDIR = os.path.expanduser("~/clj_logs")
os.makedirs(LOGDIR, exist_ok=True)
cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
state = {"last": None, "busy": False}


def log(m):
    line = f"{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {m}"
    print(line, flush=True)
    open(os.path.join(LOGDIR, "agent.log"), "a").write(line + "\n")


def publish(jid, code, out):
    if len(out) > MAX_OUT:
        h = MAX_OUT // 2
        out = out[:h] + b"\n...[TRUNCATED on VDI]...\n" + out[-h:]
    cb.set_text(f"{RES}{jid}|{code}|{base64.b64encode(out).decode()}", -1)
    cb.store()
    log(f"job {jid}: published (exit={code}, {len(out)}B)")


def run(jid, cmd):
    ok, why = is_readonly(cmd)
    if not ok:
        log(f"job {jid}: BLOCKED - {why}")
        publish(jid, 77, (f"[BLOCKED by read-only boundary] {why}\n"
                          "Deliver this as a manual command pack.").encode())
        return
    log(f"job {jid}: RUN {cmd[:200]}")
    try:
        p = subprocess.run(["bash", "-lc", cmd], capture_output=True, timeout=TIMEOUT)
        out = p.stdout + (b"\n--stderr--\n" + p.stderr if p.stderr else b"")
        code = p.returncode
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"") + f"\n[TIMEOUT after {TIMEOUT}s]".encode()
        code = 124
    open(os.path.join(LOGDIR, f"job_{jid}.log"), "wb").write(f"$ {cmd}\n\n".encode() + out)
    publish(jid, code, out)


def poll():
    if not state["busy"]:
        t = cb.wait_for_text()
        if t and t.startswith(JOB):
            try:
                _, jid, b64 = t.split("|", 2)
            except ValueError:
                return True
            if jid != state["last"]:
                state["last"], state["busy"] = jid, True
                try:
                    run(jid, base64.b64decode(b64).decode("utf-8", "replace"))
                finally:
                    state["busy"] = False
    return True


log(f"clj agent up (READ-ONLY enforced). timeout={TIMEOUT}s max_out={MAX_OUT}B")
GLib.timeout_add(1500, poll)
Gtk.main()
