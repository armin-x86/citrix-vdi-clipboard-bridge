# citrix-vdi-clipboard-bridge

Read-only command bridge that lets an AI agent run commands on a
network-isolated Linux VDI over the RDP clipboard.

## Why

Some infrastructure (VM-based environments, on-prem or private-cloud Kubernetes
clusters) is reachable only from a VDI behind a Citrix / RDP chain. The VDI has
no outbound network path, so an AI coding agent on your laptop cannot reach it
directly. Copying commands back and forth by hand is slow.

This bridge removes the manual relay. The agent calls one local command; the
command travels to the VDI over the clipboard (the one channel that already syncs
across Citrix and RDP), runs there, and the result comes back the same way. The
agent never gets network access it did not already have: the laptop and VDI only
exchange text over a channel you already use.

## Safety model

The channel is read-only to infrastructure, enforced in code on both ends by a
shared policy (`clj_policy.py`):

- It MAY read cluster / VM / infra state, and read or write the VDI's own local
  `~/workspace` (so `git clone` / `pull` work).
- It may NEVER create, modify, annotate or delete infra resources, and it may not
  open shells, tunnels or arbitrary programs.

Anything that is not provably read-only is refused. Mutating or annotating work
is never auto-sent: the agent writes a reviewed command pack to `~/clj/packs/`
and asks a human to run it by hand on the VDI.

Two layers enforce this:

1. The VDI agent checks the policy at the point of execution. Even a hand-crafted
   clipboard payload is refused there. This is the authoritative gate.
2. The client `clj.sh` refuses to transmit a non-read-only command at all (early
   feedback and defense in depth).

The policy blocks the obvious mutations plus less obvious execution vectors:
command chaining and redirection (`;`, `&&`, `|` into a writer, `>`, `$()`,
backticks), non-allowlisted binaries (`curl`, `python`, `xargs`, `sh`, ...),
wrapper tools (`env`, `command`, `xargs`, `timeout`), inline environment
assignments (for example `GIT_PAGER=...`, `GIT_SSH_COMMAND=...`), `git -c` and git
remote-helper URLs, `--kubeconfig`, `helm --post-renderer`, and `ip netns/exec`.

String-based command classification is a hardening exercise, not a formal
sandbox. The strongest backstop that does not depend on parsing is least-privilege
credentials: give the VDI identity read-only RBAC / roles on the target clusters
and VMs, so even a command that somehow slipped past the filter cannot mutate.

## Architecture

```
Client (AI agent runs here, has internet)        Linux VDI (has infra access, no internet)
+-------------------------------+                +-------------------------------+
| clj.sh puts a tagged job   ---+--  clipboard  --+-> clj_agent.py reads it       |
| on the clipboard              |   (synced by    |   checks the read-only policy |
| clj.sh reads the result    <--+--  Citrix/RDP) -+-- runs it, publishes result   |
+-------------------------------+                +-------------------------------+
```

Jobs and results are single-line, base64-framed messages on the clipboard:
`#CLJOB1|<id>|<base64 command>` going out, `#CLRES1|<id>|<exit>|<base64 output>`
coming back. The client restores the clipboard to its previous contents after
each exchange.

## Repository layout

```
citrix-vdi-clipboard-bridge/
├── client/
│   ├── clj.sh            # client helper (macOS: pbcopy/pbpaste)
│   └── clj_policy.py     # read-only policy (must match the VDI copy)
├── vdi/
│   ├── clj_agent.py      # supervised, read-only-enforced executor
│   ├── clj_policy.py     # read-only policy (must match the client copy)
│   ├── run_agent.sh      # waits for the X session, then runs the agent
│   └── clj-agent.service # systemd user unit
├── AGENTS.md            # operating contract for AI agents
├── install-client.sh
├── install-vdi.sh
└── README.md
```

The two `clj_policy.py` copies must stay identical.

## Requirements

Client:
- bash and python3
- a clipboard that syncs across the Citrix / RDP chain to the VDI
- macOS as shipped (uses `pbcopy` / `pbpaste`); see Portability below for others

VDI:
- Linux with an X11 session (built and tested on Ubuntu 22.04 with xrdp)
- `python3` and `python3-gi` with GTK 3 (no extra install needed on a desktop
  Ubuntu; no network required)
- xrdp clipboard redirection active
- a systemd user instance (standard on a logind session)

## Install

Client (on your laptop):
```bash
./install-client.sh
```
This installs into `~/clj`, and wires the contract into Claude Code
(`~/.claude/CLAUDE.md`) and Codex (`~/.codex/AGENTS.md`).

VDI (inside the X session, e.g. paste over your RDP terminal or clone the repo
there):
```bash
./install-vdi.sh
```
This installs into `~/clj` and starts the supervised `clj-agent` user service.

Manage the service:
```bash
systemctl --user status clj-agent
journalctl --user -u clj-agent -f
systemctl --user restart clj-agent
```

## Usage

```bash
~/clj/clj.sh 'kubectl --context <ctx> -n <ns> get pods'
~/clj/clj.sh 'kubectl --context <ctx> -n <ns> logs --tail=10 pod/<pod>'
~/clj/clj.sh 'kubectl config get-contexts'
~/clj/clj.sh 'git clone <url> ~/workspace/<repo>'
```

Check first that your session can reach the clipboard and that a session is open:
```bash
~/clj/clj.sh --selftest            # does this shell reach the system clipboard?
CLJ_TIMEOUT=8 ~/clj/clj.sh 'hostname'   # is a Citrix/RDP session open + agent up?
```

Exit codes: the remote command's exit code is mirrored; `77` = refused as not
read-only; `2` = timeout / no result (no Citrix/RDP session open, or the agent is
down); `4` = another session holds the bridge lock (it will take turns); `5` =
this session cannot reach the system clipboard (see `--selftest`).

Environment knobs: `CLJ_TIMEOUT` (client wait, default 180s), `CLJ_VERBOSE=1`
(print status lines), and on the VDI `CLJ_TIMEOUT` (per-command, default 150s)
and `CLJ_MAX_OUT` (output cap, default 60000 bytes).

## Token efficiency

The transport is free in tokens: the waiting, polling, and base64 all happen
inside one blocking call and never reach the model. The only tokens spent are the
bytes the command prints, so filter on the VDI and return only what you need.

## Portability

The design is client-OS-agnostic. Only the clipboard calls in `clj.sh`
(`pbcopy` / `pbpaste`) are macOS-specific. To run the client from another OS,
swap those for the local equivalent:

- Linux client: `xclip` / `xsel`, or `wl-copy` / `wl-paste` on Wayland.
- Windows client: PowerShell `Set-Clipboard` / `Get-Clipboard`.

The VDI side is unchanged. The VDI side itself assumes X11 + GTK + xrdp clipboard
redirection; a Wayland or non-xrdp server would need a different clipboard backend
in the agent.

## Limitations

- Each job returns one reply after the command exits or the VDI agent reaches
  its timeout. Streaming and watch commands such as `kubectl logs -f`,
  `kubectl get --watch`, and `tail -f` are unsupported. For pod logs, use
  `--tail=10` as shown above and omit `-f`. A client timeout ends the local
  wait and sends no cancellation to the VDI.
- The clipboard is a single shared resource, so only one bridge exchange can run
  at a time. Calls are serialized automatically with a mkdir-based lock, so two
  agents or two sessions can both use the bridge safely; they take turns (a
  waiting call can block up to `CLJ_LOCK_WAIT` seconds, then exits `4`).
- The client process must be able to reach the real system clipboard. A sandboxed
  shell (for example an agent that runs commands in a restricted sandbox) may not
  have pasteboard access, in which case jobs never reach the VDI and calls time
  out. Confirm with `clj.sh --selftest` (exit `5` means no clipboard reach).
- The bridge can read secrets if asked (for example `kubectl get secret -o yaml`).
  That is a separate concern from mutation; restrict it with read-only RBAC on the
  VDI identity if it matters.

## Notes

Adapt the context names, hostnames and repo paths in your own docs to your
environment. Nothing here is specific to any one organization.
