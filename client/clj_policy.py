#!/usr/bin/env python3
"""clj_policy.py - read-only / infra-safe command gate for the VDI bridge.

is_readonly(cmd) -> (ok: bool, reason: str)

This SAME file lives on the client (used by clj.sh as a pre-send check) and on
the VDI (imported by clj_agent.py as the authoritative execution gate). Keep the
two copies identical.

Boundary:
  * The auto channel MAY read cluster / VM / infra state.
  * It MAY read and write the VDI's own local workspace (git clone/pull, etc.).
  * It may NEVER create / modify / annotate / delete infra resources, nor open
    shells, tunnels or arbitrary programs.
Anything not provably read-only is rejected, and must be delivered as a MANUAL
command pack for a human to run on the VDI instead.
"""
import shlex, sys, re

ENV_ASSIGN = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*=')   # leading VAR=value

# No command chaining, redirection, or substitution on the auto channel.
# '|' IS allowed (pipelines); every stage is still checked individually.
FORBIDDEN_SUBSTR = ["`", "$(", ">", "<", ";", "&", "\n", "\r"]

# Flags that take a separate value ("--flag value"): the value must be skipped
# when locating the subcommand, or it gets mistaken for the verb.
KUBECTL_VF = {"--context", "--namespace", "-n", "--cluster",
    "--user", "--as", "--as-group", "--as-uid", "--token", "--server", "-s",
    "--request-timeout", "--cache-dir", "--tls-server-name",
    "--client-certificate", "--client-key", "--certificate-authority",
    "-o", "--output", "--chunk-size", "-l", "--selector", "--field-selector"}
HELM_VF = {"-n", "--namespace", "--kube-context",
    "--kube-apiserver", "--registry-config", "--repository-cache",
    "--repository-config", "-o", "--output", "--kube-as-user",
    "--kube-token", "--kube-ca-file"}
GIT_VF = {"-C", "--git-dir", "--work-tree", "--namespace"}
VIRSH_VF = {"-c", "--connect", "-l", "--log"}
OPENSTACK_VF = {"--os-cloud", "--os-auth-url", "--os-project-name",
    "--os-username", "--os-password", "--os-region-name", "--os-interface",
    "--os-identity-api-version", "--os-project-domain-name",
    "--os-user-domain-name", "-f", "--format", "-c", "--column"}

KUBECTL_RO = {"get", "describe", "logs", "top", "explain", "api-resources",
    "api-versions", "version", "cluster-info", "events", "diff", "kustomize"}
KUBECTL_SUB = {
    "config":  {"view", "get-contexts", "current-context",
                "get-clusters", "get-users"},
    "auth":    {"can-i", "whoami"},
    "rollout": {"status", "history"},
}
HELM_RO = {"list", "ls", "status", "get", "history", "show", "version", "repo",
    "search", "template", "env", "dependency", "dep", "lint"}
GIT_RO  = {"status", "log", "diff", "show", "branch", "remote", "rev-parse",
    "ls-remote", "ls-files", "describe", "config", "fetch", "pull", "clone",
    "blame", "tag", "shortlog", "for-each-ref", "cat-file", "symbolic-ref",
    "grep", "reflog", "whatchanged", "show-ref"}
VIRSH_RO = {"list", "dominfo", "domstate", "dumpxml", "net-list", "net-info",
    "net-dumpxml", "pool-list", "pool-info", "vol-list", "nodeinfo", "version",
    "capabilities", "domstats", "domiflist", "domblklist", "domifaddr", "uri",
    "hostname"}
OPENSTACK_READ   = {"list", "show", "get", "stats"}
OPENSTACK_MUTATE = {"create", "delete", "set", "unset", "add", "remove",
    "update", "save", "start", "stop", "reboot", "resize", "rebuild", "migrate",
    "pause", "unpause", "suspend", "resume", "lock", "unlock", "shelve",
    "unshelve", "rescue", "unrescue", "boot", "restore", "fail", "evacuate",
    "backup", "import"}

SAFE_TOOLS = {
    "cat", "ls", "head", "tail", "wc", "grep", "egrep", "fgrep", "zgrep",
    "sort", "uniq", "cut", "jq", "yq", "column", "echo", "printf", "stat",
    "file", "df", "du", "free", "uptime", "uname", "hostname", "id", "whoami",
    "date", "pwd", "which", "type", "basename", "dirname",
    "readlink", "realpath", "ps", "ss", "ip", "dig", "nslookup", "host",
    "nproc", "lscpu", "lsblk", "getent", "true", "false", "tr", "nl", "rev",
    "comm", "paste",
    "kubectl", "oc", "helm", "git", "virsh", "openstack", "kubectx", "kubens",
}
BLOCKED_FIND = {"-exec", "-execdir", "-delete", "-fprint", "-fprintf",
                "-ok", "-okdir", "-fls"}


def _positional(args, value_flags):
    """Positional tokens, skipping flags and the values of value-taking flags."""
    out, skip = [], False
    for t in args:
        if skip:
            skip = False
            continue
        if t.startswith("-"):
            if "=" not in t and t in value_flags:
                skip = True
            continue
        out.append(t)
    return out


def _check_stage(tokens):
    if ENV_ASSIGN.match(tokens[0]):
        return False, ("inline environment assignments are not allowed on the "
                       "auto channel (they can inject executable config)")
    binary = tokens[0].split("/")[-1]
    args = tokens[1:]
    if binary not in SAFE_TOOLS:
        return False, f"'{binary}' is not on the read-only allowlist"

    if binary in ("kubectl", "oc"):
        if any(a == "--kubeconfig" or a.startswith("--kubeconfig=") for a in args):
            return False, "--kubeconfig is not allowed on the auto channel"
        pos = _positional(args, KUBECTL_VF)
        if not pos:
            return True, ""
        verb = pos[0]
        if verb in KUBECTL_SUB:
            if len(pos) > 1 and pos[1] not in KUBECTL_SUB[verb]:
                return False, f"kubectl {verb} {pos[1]} is not read-only"
            return True, ""
        if verb not in KUBECTL_RO:
            return False, f"kubectl '{verb}' is not a read-only verb"
        return True, ""
    if binary == "helm":
        if any(a in ("--kubeconfig", "--post-renderer")
               or a.startswith(("--kubeconfig=", "--post-renderer=",
                                "--post-renderer-args=")) for a in args):
            return False, "helm exec/kubeconfig flags are not allowed"
        pos = _positional(args, HELM_VF)
        if pos and pos[0] not in HELM_RO:
            return False, f"helm '{pos[0]}' is not read-only"
        return True, ""
    if binary == "git":
        if any(a in ("-c", "--config-env", "--exec-path", "--upload-pack",
                     "--receive-pack", "--exec") or
               a.startswith(("--exec-path=", "--config-env=", "--upload-pack=",
                             "--receive-pack=")) for a in args):
            return False, "git config/exec flags are not allowed on the auto channel"
        if any("::" in a for a in args):
            return False, "git remote-helper URLs are not allowed on the auto channel"
        pos = _positional(args, GIT_VF)
        if pos and pos[0] not in GIT_RO:
            return False, f"git '{pos[0]}' is not allowed on the auto channel"
        return True, ""
    if binary == "virsh":
        pos = _positional(args, VIRSH_VF)
        if pos and pos[0] not in VIRSH_RO:
            return False, f"virsh '{pos[0]}' is not read-only"
        return True, ""
    if binary == "openstack":
        pos = _positional(args, OPENSTACK_VF)
        if set(pos) & OPENSTACK_MUTATE:
            return False, "openstack command contains a mutating action"
        if not (set(pos) & OPENSTACK_READ):
            return False, "openstack command must be list/show/get/stats"
        return True, ""
    if binary == "find":
        bad = [t for t in args if t in BLOCKED_FIND]
        if bad:
            return False, f"find {bad[0]} can modify or execute"
        return True, ""
    if binary == "ip":
        if any(a in ("exec", "netns") for a in args):
            return False, "ip netns/exec is not allowed on the auto channel"
        return True, ""
    return True, ""


def is_readonly(cmd):
    if not cmd or not cmd.strip():
        return False, "empty command"
    for s in FORBIDDEN_SUBSTR:
        if s in cmd:
            return False, (f"contains {s!r}: no chaining / redirection / "
                           "substitution on the auto channel")
    for stage in cmd.split("|"):
        try:
            toks = shlex.split(stage)
        except ValueError as e:
            return False, f"unparseable stage ({e})"
        if not toks:
            return False, "empty pipeline stage"
        ok, why = _check_stage(toks)
        if not ok:
            return ok, why
    return True, ""


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()
    ok, why = is_readonly(cmd)
    if not ok:
        sys.stderr.write("BLOCKED (read-only boundary): " + why + "\n")
        sys.exit(1)
    sys.exit(0)
