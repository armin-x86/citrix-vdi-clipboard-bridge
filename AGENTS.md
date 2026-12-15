# VDI bridge: how AI agents operate the remote VDI

There is a Linux VDI reachable only through a Citrix / RDP chain. The AI agent
runs on the client (laptop) and cannot reach the VDI over the network. The only
link is a clipboard bridge. This file is the contract for using it.

## The one command you have

```bash
~/clj/clj.sh '<a single read-only command>'
```

It sends the command to the VDI, waits for the result, prints the remote
stdout+stderr, and exits with the remote command's exit code. It restores the
client clipboard afterward. Latency is a few seconds per call (clipboard poll).

Special exit codes from `clj.sh` itself:
- `77` = refused: the command is not read-only (see the boundary below). Do not
  retry variants to get around it. Switch to a manual command pack.
- `2`  = timeout / no result (the VDI agent may be down, or no Citrix/RDP session
  is open).
- `4`  = another session holds the bridge lock; it will serialize, but if it
  persists something is stuck.
- `5`  = this session cannot reach the system clipboard (see `--selftest`).

Example:
```bash
~/clj/clj.sh 'kubectl --context <ctx> -n kube-system get pods -o wide'
```

## Send commands that finish with one reply

Send only finite commands that exit on their own. The VDI agent collects output
and sends a single reply when the command exits or reaches its timeout. It
cannot forward incremental output. Never send follow or watch commands through
the bridge, including `kubectl logs -f`, `kubectl get --watch`, and `tail -f`.
A client timeout ends the wait locally and sends no cancellation to the VDI.

For pod logs, request a bounded snapshot with `--tail` and omit `-f`.

```bash
~/clj/clj.sh 'kubectl --context <ctx> -n <ns> logs --tail=10 pod/<pod>'
```

## Check the session first

The bridge works only while a Citrix/RDP session to the VDI is open, and only
from a session that can reach the system clipboard. Two checks:

1. Can THIS session reach the clipboard at all?
   ```bash
   ~/clj/clj.sh --selftest
   ```
   Exit `0` = clipboard reachable. Exit `5` = this shell cannot reach the system
   clipboard (commonly a sandboxed agent shell); the bridge cannot work from here,
   so tell the user and stop.
2. Is a Citrix/RDP session open and the agent up?
   ```bash
   CLJ_TIMEOUT=8 ~/clj/clj.sh 'hostname'
   ```
   Exit `0` means live, so proceed. Exit `2` (timeout) means no live session: ask
   the user to open the Citrix/RDP session to the VDI, then wait. Do not keep
   retrying.

## The hard boundary: read this before every remote action

The bridge is a read-only channel to infrastructure. This is enforced in code on
both ends (`clj_policy.py`). You cannot talk your way past it, and you should not
try.

Allowed on the auto channel (via `clj.sh`):
- Reading cluster / VM / infra state: `kubectl get|describe|logs|top|events|
  explain|version|api-resources|cluster-info|diff`, `helm list|status|get|
  history|show|template`, `virsh list|dominfo|dumpxml|...`,
  `openstack ... list|show`.
- Reading files and running read-only shell tools in a single pipeline (no `;`,
  `&&`, `>`, `$()`, backticks): `cat ls grep jq head tail wc cut sort uniq df du
  ps ss ip ...`.
- Local workspace writes are fine (they do not touch infra): `git clone`,
  `git pull`, `git fetch`, `git log|diff|status|show`.

Never auto-send these. They MUST become a manual command pack:
- Any mutation or annotation of infra: `kubectl apply|create|delete|edit|patch|
  replace|scale|annotate|label|cordon|drain|taint|rollout restart|set ...`,
  `helm install|upgrade|uninstall|rollback`, `virsh start|destroy|define|...`,
  `openstack ... create|delete|set|add|remove`, `git push`.
- Anything that opens a shell or arbitrary program on the VDI: `kubectl exec|run|
  debug|attach|cp|port-forward`, `ssh`, `bash -c`, `awk`, `xargs`, `sudo`,
  inline `VAR=value` env assignments, `git -c`, etc.

### How to do a mutating or annotating change
Do not send it. Write a reviewed script to `~/clj/packs/<id>-<desc>.sh` on the
client, explain exactly what it does and why, and ask the user to run it by hand
in the VDI after they have read it. The human is the approval gate, on the client
side, and the execution is manual. Nothing mutating is ever shipped automatically.

## kubectl contexts
- List contexts read-only: `~/clj/clj.sh 'kubectl config get-contexts'`.
- Always target explicitly with `--context <ctx>` (and `-n <ns>`). Do not rely on
  the current context and do not switch it (`kubectl config use-context` is
  blocked on purpose; pass `--context` every time).

## git / repositories on the VDI
- Clone or update repos into `~/workspace` on the VDI when you need the code there:
  `~/clj/clj.sh 'git clone <url> ~/workspace/<repo>'`
  `~/clj/clj.sh 'git -C ~/workspace/<repo> pull --ff-only'`
- Read them with `git -C ~/workspace/<repo> log|diff|show`, `cat`, `grep`.

## Keep output small: it is the only real cost
The bridge transport is free in tokens (the waiting, polling, and base64 all
happen inside one blocking call and never reach the model). The only tokens spent
are the bytes the command prints. Filter on the VDI and return only what you need;
the pipeline runs remotely for free:
- Prefer `-o name`, label selectors, `--field-selector`, `grep`, `jq -r`,
  `wc -l`, `head`/`tail`, `sort | uniq -c` over dumping full objects.
- Ask a narrow question per call (one namespace, one resource) instead of `-A`
  dumps.
- Output is capped (~60 KB, head+tail) and truncation is marked; treat a
  truncation as a sign to narrow the query, not to raise the cap.
- You cannot redirect to a file on the auto channel (`>` is blocked); a large
  artifact to collect is a manual command pack.
