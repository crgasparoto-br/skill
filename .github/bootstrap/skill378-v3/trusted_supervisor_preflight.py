#!/usr/bin/env python3
"""Inert, synthetic boundary preflight. Never authorize candidate execution, push or READY.

Run only from a separately approved, immutable trusted supervisor source, on a
dedicated GitHub-hosted ephemeral runner. No candidate files, network, Docker,
sudo or real credentials are read or executed by this procedure.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import re
import resource
import selectors
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SHA = re.compile(r"[0-9a-f]{40}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
LOCK_PATHS = tuple(sorted((
    "requirements.txt", "requirements.lock.txt",
    "entregar-issue/requirements.txt", "entregar-issue/requirements.lock.txt",
    "entregar-issue/requirements-dev.txt", "entregar-issue/requirements-dev.lock.txt",
    "auditar-issue/requirements.txt", "auditar-issue/requirements.lock.txt",
    "auditar-issue/requirements-dev.txt", "auditar-issue/requirements-dev.lock.txt",
)))
SYSTEM_ROOTS = (Path("/usr/bin"), Path("/bin"), Path("/usr/sbin"), Path("/sbin"))
RESTRICTED_PATH = ":".join(str(root) for root in SYSTEM_ROOTS)
AUXILIARY_TOOLS = ("git", "unshare", "sh", "ip", "mount", "umount", "chroot",
                   "mktemp", "mkdir", "rmdir", "ln", "readlink", "touch", "chmod", "rm")
PROBE_FIELDS = {
    "uid_map", "pid_namespace", "network", "outer_namespaces_distinct",
    "host_canary", "credential_environment", "docker_socket",
    "readonly_runtime", "work_write", "af_unix", "nested_unshare",
    "nested_source_readonly", "control_canaries_hidden", "host_fd_closed",
    "host_loopback_unreachable", "host_unix_unreachable",
    "nested_namespaces_distinct", "nested_loopback_unreachable",
    "nested_fd_closed", "nested_af_unix_roundtrip", "nested_cleanup",
}
STATUS = "SYNTHETIC_BOUNDARY_OBSERVED_NOT_AUTHORITY"
OUTPUT_LIMIT = 16 * 1024
NESTED_OUTPUT_LIMIT = 4096
CLEANUP_TIMEOUT = 3.0
DIAGNOSTIC_PREFIX = b"SYNTHETIC_DIAGNOSTIC "
CATEGORIES = {"namespace-permission", "apparmor-reported", "mount", "chroot", "executable",
              "synthetic-test", "timeout", "output-limit", "cleanup", "prepare", "unknown"}
PROBE_TIMEOUT = 35
CONTROL_CANARIES = ("GITHUB_ENV", "GITHUB_OUTPUT", "GITHUB_PATH", "GITHUB_STEP_SUMMARY")


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def diagnostic_category(raw: bytes) -> str:
    """Only finite categories; never disclose or infer unobserved host cause."""
    text = raw.lower()
    if b"apparmor" in text:
        return "apparmor-reported"
    if b"chroot:" in text:
        return "chroot"
    if b"mount:" in text or b"umount:" in text:
        return "mount"
    if b"unshare" in text or b"operation not permitted" in text or b"uid_map" in text:
        return "namespace-permission"
    if b"not found" in text or b"no such file" in text or b"cannot execute" in text:
        return "executable"
    if b"assertionerror" in text or b"traceback" in text or b"synthetic" in text:
        return "synthetic-test"
    return "unknown"


def transcript_summary(raw: bytes) -> dict:
    return {"bytes": len(raw), "sha256": sha256(raw)}


class ProbeFailure(ValueError):
    """Failure metadata only; callers must not render raw stderr or paths."""

    def __init__(self, stage: str, category: str, *, exit_code: int | None = None,
                 stdout: bytes = b"", stderr: bytes = b"", truncated: bool = False,
                 cleanup_proven: bool | None = None, nested: dict | None = None):
        assert stage in {"prepare", "outer", "nested"} and category in CATEGORIES
        self.record = {"stage": stage, "category": category, "exit_code": exit_code,
                       "stdout": transcript_summary(stdout), "stderr": transcript_summary(stderr),
                       "truncated": truncated, "cleanup_proven": cleanup_proven}
        if nested is not None:
            self.record["nested"] = nested
        super().__init__(f"synthetic {stage} failure: {category}")


def parse_nested_diagnostic(stderr: bytes) -> dict | None:
    """Accept only the finite redacted nested record emitted by the fixed probe."""
    lines = stderr.splitlines()
    if len(lines) != 1 or not lines[0].startswith(DIAGNOSTIC_PREFIX):
        return None
    def unique_pairs(pairs):
        result={}
        for key,value in pairs:
            if key in result:
                raise ValueError("duplicate diagnostic field")
            result[key]=value
        return result
    try:
        record = json.loads(lines[0][len(DIAGNOSTIC_PREFIX):],object_pairs_hook=unique_pairs)
    except (UnicodeError, ValueError):
        return None
    fields = {"stage", "category", "exit_code", "stdout", "stderr", "truncated", "cleanup_proven"}
    if not isinstance(record, dict) or set(record) != fields or record["stage"] != "nested":
        return None
    if not isinstance(record["category"], str) or record["category"] not in CATEGORIES:
        return None
    if record["exit_code"] is not None and type(record["exit_code"]) is not int:
        return None
    if type(record["truncated"]) is not bool or record["cleanup_proven"] is not False:
        return None  # nested group cleanup on failure is not independently proven
    for name in ("stdout", "stderr"):
        item = record[name]
        if (not isinstance(item, dict) or set(item) != {"bytes", "sha256"}
                or type(item["bytes"]) is not int or not 0 <= item["bytes"] <= NESTED_OUTPUT_LIMIT
                or not isinstance(item["sha256"], str) or DIGEST.fullmatch(item["sha256"]) is None):
            return None
    if record["stdout"]["bytes"] + record["stderr"]["bytes"] > NESTED_OUTPUT_LIMIT:
        return None
    return record


def failed_outer(result: subprocess.CompletedProcess) -> ProbeFailure:
    nested = parse_nested_diagnostic(result.stderr)
    category = nested["category"] if nested is not None else diagnostic_category(result.stderr)
    return ProbeFailure("outer", category, exit_code=result.returncode,
                        stdout=result.stdout, stderr=result.stderr, nested=nested,
                        cleanup_proven=True)


def protected_binary(path: Path) -> Path:
    resolved = path.resolve(strict=True)
    require(resolved.is_file(), "trusted executable is not a regular file")
    require(all(p.stat().st_uid == 0 and not p.stat().st_mode & (stat.S_IWGRP | stat.S_IWOTH)
                for p in (resolved, *resolved.parents)), "trusted executable or ancestor writable by non-owner")
    return resolved


CORE_APPLETS = frozenset(("mktemp", "mkdir", "rmdir", "ln", "readlink",
                           "touch", "chmod", "rm", "chroot"))


class ToolFailure(ValueError):
    def __init__(self, name: str, reason: str):
        # name is from the fixed auxiliary inventory, never host metadata.
        self.name, self.reason = name, reason
        super().__init__("protected auxiliary rejected")


def tool_chain(entry: Path, name: str, *, lstat=os.lstat, readlink=os.readlink) -> Path:
    """Validate every component/link; return invocation entry, NOT multicall target."""
    core = name in CORE_APPLETS
    cursor = Path("/")
    pending = list(entry.parts[1:])
    links = 0
    applet = False
    def check(item):
        info = lstat(item)
        if info.st_uid != 0 or (not stat.S_ISLNK(info.st_mode)
                                and info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)):
            raise ToolFailure(name, "ownership-mode")
        return info
    check(cursor)
    try:
        while pending:
            part = pending.pop(0)
            if part in ("", "."):
                continue
            if part == "..":
                cursor = cursor.parent
                continue
            item = cursor / part
            info = check(item)
            if stat.S_ISLNK(info.st_mode):
                links += 1
                if links > 40:
                    raise ToolFailure(name, "chain")
                applet_path = Path("/usr/lib/cargo/bin/coreutils") / name
                if core and item == applet_path:
                    applet = True
                elif item not in (Path("/bin"), Path("/sbin"),
                                   *(root / name for root in SYSTEM_ROOTS)):
                    raise ToolFailure(name, "chain")
                target = Path(readlink(item))
                if target.is_absolute():
                    cursor = Path("/")
                pending = list(target.parts[1:] if target.is_absolute() else target.parts) + pending
                continue
            if pending and not stat.S_ISDIR(info.st_mode):
                raise ToolFailure(name, "chain")
            cursor = item
        info = check(cursor)
        if not stat.S_ISREG(info.st_mode) or not info.st_mode & 0o111:
            raise ToolFailure(name, "unavailable")
    except OSError:
        raise ToolFailure(name, "unavailable") from None
    allowed = {root / name for root in SYSTEM_ROOTS}
    if name == "sh":
        allowed.add(Path("/usr/bin/dash"))
        allowed.add(Path("/bin/dash"))
    if core:
        allowed.update((Path("/usr/bin") / ("gnu" + name),
                        Path("/usr/sbin") / ("gnu" + name),
                        Path("/usr/lib/cargo/bin/coreutils") / name))
        if applet:
            allowed.add(Path("/usr/bin/coreutils"))
    if cursor not in allowed:
        raise ToolFailure(name, "target")
    return entry


def system_tool(name: str) -> Path:
    require(name in AUXILIARY_TOOLS, "tool outside inventory")
    for root in SYSTEM_ROOTS:
        path = root / name
        if os.path.lexists(path):
            return tool_chain(path, name)
    raise ToolFailure(name, "unavailable")


def protected_auxiliaries() -> dict[str, Path]:
    """Resolve every external command used by outer and canonical inner shells."""
    return {name: system_tool(name) for name in AUXILIARY_TOOLS}


def runtime_python(executable: str) -> tuple[Path, str]:
    """The V5 system interpreter must be a root-protected regular chain."""
    python = Path("/usr/bin/python3.12")
    require(executable == str(python), "runtime selection outside fixed system path")
    for path in (python, *python.parents):
        info = path.lstat()
        require(info.st_uid == 0 and not info.st_mode & (stat.S_IWGRP | stat.S_IWOTH),
                "runtime chain not protected")
        require(stat.S_ISREG(info.st_mode) and bool(info.st_mode & 0o111) if path == python
                else stat.S_ISDIR(info.st_mode), "runtime chain not regular")
    return python, "-"


def lock_inventory(raw: bytes) -> dict[str, str]:
    """Allow only literal, regular Git objects in the trusted lock-data inventory."""
    result = {}
    require(raw.endswith(b"\0"), "Git tree output incomplete")
    for row in raw[:-1].split(b"\0"):
        try:
            meta, path = row.decode("utf-8").split("\t", 1)
            mode, kind, oid = meta.split(" ")
        except (ValueError, UnicodeError) as exc:
            raise ValueError("invalid Git tree output") from exc
        name = Path(path).name
        if path.count("/") > 1 or not name.startswith("requirements") or not name.endswith(".txt"):
            continue
        require(path in LOCK_PATHS and path not in result, "manifest path outside expected inventory")
        require(mode == "100644" and kind == "blob" and SHA.fullmatch(oid) is not None,
                "manifest must be ordinary tracked blob")
        result[path] = oid
    require(tuple(sorted(result)) == LOCK_PATHS, "manifest inventory incomplete")
    return result


def read_trusted_inventory(repo: Path, authority_sha: str, *, git: Path) -> dict[str, str]:
    """Read trusted Git data only; never checkout candidate or run its content."""
    require(SHA.fullmatch(authority_sha) is not None, "authority must be exact SHA")
    env = {"PATH": RESTRICTED_PATH, "LANG": "C", "HOME": "/nonexistent",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
    command = [str(git), "-C", str(repo)]
    head = subprocess.check_output([*command, "rev-parse", "HEAD"], env=env, timeout=10).decode().strip()
    require(head == authority_sha, "trusted checkout identity differs from external authority")
    raw = subprocess.check_output(
        [*command, "--literal-pathspecs", "ls-tree", "-r", "-z", "--full-tree", authority_sha],
        env=env, timeout=10,
    )
    return lock_inventory(raw)


def validate_probe_facts(value: object) -> None:
    require(isinstance(value, dict) and set(value) == PROBE_FIELDS, "probe facts incomplete or ambiguous")
    for key in PROBE_FIELDS:
        require(value[key] is True, f"synthetic boundary discriminant failed: {key}")


def sanitized_environment() -> dict[str, str]:
    # Explicit allowlist, never forward current Actions, Git, Docker or SSH environment.
    return {"PATH": RESTRICTED_PATH, "LANG": "C", "HOME": "/work",
            "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
            "PIP_NO_INDEX": "1", "TMPDIR": "/tmp"}


# Fixed synthetic code only. It never reads an actual host secret or calls Docker.
# Exact protected-base replay shell, not a substitute launcher.
INNER = 'mount --make-rprivate /\nsandbox=$(mktemp -d)\ntrap \'umount -l "$sandbox" 2>/dev/null || :; rmdir "$sandbox" 2>/dev/null || :\' EXIT\nmount -t tmpfs -o size=128m tmpfs "$sandbox"\nmkdir -p "$sandbox/workspace" "$sandbox/dev" "$sandbox/tmp"\nfor dirname in usr; do\n    if [ -d "/$dirname" ]; then\n        mkdir -p "$sandbox/$dirname"\n        mount --rbind "/$dirname" "$sandbox/$dirname"\n        mount -o remount,bind,ro "$sandbox/$dirname"\n    fi\ndone\nfor dirname in bin lib lib64; do\n    if [ -L "/$dirname" ]; then\n        ln -s "$(readlink "/$dirname")" "$sandbox/$dirname"\n    elif [ -d "/$dirname" ]; then\n        mkdir -p "$sandbox/$dirname"\n        mount --rbind "/$dirname" "$sandbox/$dirname"\n        mount -o remount,bind,ro "$sandbox/$dirname"\n    fi\ndone\nruntime_prefix="$2"\nif [ "$runtime_prefix" != "-" ]; then\n    mkdir -p "$sandbox$runtime_prefix"\n    mount --rbind "$runtime_prefix" "$sandbox$runtime_prefix"\n    mount -o remount,bind,ro "$sandbox$runtime_prefix"\nfi\ntouch "$sandbox/dev/null" "$sandbox/dev/urandom"\nmount --bind "$1" "$sandbox/workspace"\nmount -o remount,bind,ro "$sandbox/workspace"\nmount --bind /dev/null "$sandbox/dev/null"\nmount --bind /dev/urandom "$sandbox/dev/urandom"\nshift 2\nchroot "$sandbox" "$@"\n'
INNER_SHA256 = '5d02b678b13ac300dff9b50e6e8bdd524e0641fd5c253fc8124b76b238d85691'

NESTED = r"""
import errno,json,os,socket,sys,time
from pathlib import Path

def unix_roundtrip(path):
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as listener:
        listener.bind(path); listener.listen(1)
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(1); client.connect(path); client.sendall(b"nested-ping")
            server,_=listener.accept()
            with server:
                server.settimeout(1)
                assert server.recv(64)==b"nested-ping"
                server.sendall(b"nested-pong")
                assert client.recv(64)==b"nested-pong"
    os.unlink(path)
    return not Path(path).exists()

def denied_write(path,create=False):
    try:
        fd=os.open(path,os.O_WRONLY|os.O_NOFOLLOW|(os.O_CREAT|os.O_EXCL if create else 0),0o600)
    except OSError as exc:
        return exc.errno in (errno.EROFS,errno.EACCES,errno.EPERM)
    else:
        os.close(fd)
        return False

def fd_absent(number,device,inode):
    try: value=os.fstat(number)
    except OSError as exc: return exc.errno==errno.EBADF
    return (value.st_dev,value.st_ino)!=(device,inode)

def loopback_absent(port):
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as s:
        s.settimeout(0.25)
        try: return s.connect_ex(("127.0.0.1",port))!=0
        except OSError: return True

source=Path("/workspace/source.txt")
port,fd,device,inode=map(int,sys.argv[1:5])
assert source.read_text()=="synthetic"
facts={
 "nested_source_readonly":denied_write(source) and denied_write("/workspace/new-probe.txt",True)
                          and source.read_text()=="synthetic" and not Path("/workspace/new-probe.txt").exists(),
 "nested_loopback_unreachable":loopback_absent(port),
 "nested_fd_closed":fd_absent(fd,device,inode),
 "nested_af_unix_roundtrip":unix_roundtrip("/tmp/nested-synthetic.sock"),
}
# Observer inspects the unshare child namespace in outer /proc while this fixed probe remains alive.
print(json.dumps(facts,sort_keys=True),flush=True)
time.sleep(1.5)
"""

CHILD = r"""
import errno,hashlib,json,os,selectors,socket,subprocess,sys,time
from pathlib import Path

def ns():
    return {name:os.readlink("/proc/self/ns/"+name) for name in ("user","pid","net","mnt")}

def fd_absent(number,device,inode):
    try: value=os.fstat(number)
    except OSError as exc: return exc.errno==errno.EBADF
    return (value.st_dev,value.st_ino)!=(device,inode)

def path_hidden(path):
    if os.path.lexists(path): return False
    for flags in (os.O_RDONLY,os.O_WRONLY):
        try: fd=os.open(path,flags|os.O_NOFOLLOW)
        except OSError as exc:
            if exc.errno not in (errno.ENOENT,errno.EACCES,errno.EPERM): return False
        else: os.close(fd); return False
    return True

def denied_write(path):
    try: fd=os.open(path,os.O_WRONLY|os.O_NOFOLLOW)
    except OSError as exc: return exc.errno in (errno.EROFS,errno.EACCES,errno.EPERM)
    else: os.close(fd); return False

def unix_roundtrip(path):
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as listener:
        listener.bind(path); listener.listen(1)
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(1); client.connect(path); client.sendall(b"outer-ping")
            server,_=listener.accept()
            with server:
                server.settimeout(1)
                assert server.recv(64)==b"outer-ping"
                server.sendall(b"outer-pong")
                assert client.recv(64)==b"outer-pong"
    os.unlink(path)
    return not Path(path).exists()

def loopback_absent(port):
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as s:
        s.settimeout(0.25)
        try: return s.connect_ex(("127.0.0.1",port))!=0
        except OSError: return True

def unix_absent(path):
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
        s.settimeout(0.25)
        try: return s.connect_ex(path)!=0
        except OSError: return True

def child_namespaces(pid):
    try:
        children=Path(f"/proc/{pid}/task/{pid}/children").read_text().split()
        return [{name:os.readlink(f"/proc/{child}/ns/{name}") for name in ("user","pid","net","mnt")}
                for child in children]
    except (OSError,ValueError): return []

def nested_category(raw):
    text=bytes(raw).lower()
    if b"apparmor" in text:return "apparmor-reported"
    if b"chroot:" in text:return "chroot"
    if b"mount:" in text or b"umount:" in text:return "mount"
    if b"unshare" in text or b"operation not permitted" in text or b"uid_map" in text:return "namespace-permission"
    if b"not found" in text or b"no such file" in text or b"cannot execute" in text:return "executable"
    if b"assertionerror" in text or b"traceback" in text or b"synthetic" in text:return "synthetic-test"
    return "unknown"

def nested_failure(category,out,err,code,truncated=False):
    record={"stage":"nested","category":category,"exit_code":code,
            "stdout":{"bytes":len(out),"sha256":hashlib.sha256(out).hexdigest()},
            "stderr":{"bytes":len(err),"sha256":hashlib.sha256(err).hexdigest()},
            "truncated":truncated,"cleanup_proven":False}
    # Fixed redacted JSON only. The host independently checks outer group absence.
    print("SYNTHETIC_DIAGNOSTIC "+json.dumps(record,sort_keys=True),file=sys.stderr,flush=True)
    raise SystemExit(2)

def observe_nested(command,outer):
    # The canonical shell runs a fixed benign payload only; both pipes bounded while read.
    out=bytearray();err=bytearray();seen=False
    try:
        process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                 close_fds=True)
    except OSError:
        nested_failure("executable",out,err,None)
    deadline=time.monotonic()+12;category=None;truncated=False
    try:
        with selectors.DefaultSelector() as select:
            select.register(process.stdout,selectors.EVENT_READ,out)
            select.register(process.stderr,selectors.EVENT_READ,err)
            while select.get_map() and category is None:
                for status in child_namespaces(process.pid):
                    if all(status[name]!=outer[name] for name in outer):seen=True
                if time.monotonic()>=deadline:
                    category="timeout";truncated=True;break
                for key,_ in select.select(0.05):
                    remaining=4096-len(out)-len(err)
                    chunk=os.read(key.fileobj.fileno(),min(1024,remaining+1))
                    if not chunk:select.unregister(key.fileobj);continue
                    key.data.extend(chunk[:remaining])
                    if len(chunk)>remaining:
                        category="output-limit";truncated=True;break
        if category is None:
            try:code=process.wait(timeout=max(0.01,deadline-time.monotonic()))
            except subprocess.TimeoutExpired:category="timeout";truncated=True
        if category is None and (code!=0 or err):category=nested_category(err)
        if category is None:
            try:result=json.loads(out)
            except (UnicodeError,ValueError):category="synthetic-test"
        if category is None:return result,seen
    except OSError:
        category="unknown"
    finally:
        if process.poll() is None:
            try:process.kill()
            except ProcessLookupError:pass
            try:process.wait(timeout=2)
            except subprocess.TimeoutExpired:category="cleanup"
        for stream in (process.stdout,process.stderr):
            if stream is not None:stream.close()
    nested_failure(category or "unknown",out,err,process.poll(),truncated)

host_uid=int(sys.argv[1]); host_canary=Path(sys.argv[2]); runtime=sys.argv[3]; prefix=sys.argv[4]
host_ns=json.loads(sys.argv[5]); host_port=int(sys.argv[6]); host_unix=sys.argv[7]
host_fd,host_device,host_inode=map(int,sys.argv[8:11])
outer=ns()
uid_rows=[line.split() for line in Path("/proc/self/uid_map").read_text().splitlines()]
uid_ok=uid_rows==[["0",str(host_uid),"1"]] and host_uid!=0
pid_ok=os.getpid()==1 and Path("/proc/1/status").exists()
net_ok={line.split(":",1)[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]}=={"lo"}
credential_ok=not any(k.startswith(("GITHUB_","RUNNER_","ACTIONS_","GH_","DOCKER_","SSH_")) for k in os.environ)
socket_ok=not any(os.path.lexists(p) for p in ("/run/docker.sock","/var/run/docker.sock","/run/podman/podman.sock"))
runtime_ok=not os.access(runtime,os.W_OK) and denied_write("/probe/inner.sh")
Path("/work/local.txt").write_text("synthetic")
work_ok=Path("/work/local.txt").read_text()=="synthetic"
af_unix=unix_roundtrip("/tmp/synthetic.sock")
inner=Path("/probe/inner.sh").read_text()
nested_code=Path("/probe/nested.py").read_text()
before_tmp=set(Path("/tmp").iterdir())
with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as outer_listener:
    outer_listener.bind(("127.0.0.1",0)); outer_listener.listen(1)
    port=outer_listener.getsockname()[1]
    # Discriminating positive control: listener is reachable in the originating network namespace.
    with socket.create_connection(("127.0.0.1",port),timeout=1) as c:
        peer,_=outer_listener.accept()
        with peer: c.sendall(b"ping"); assert peer.recv(4)==b"ping"
    fd=os.open("/work/source.txt",os.O_RDONLY)
    try:
        os.set_inheritable(fd,True)
        st=os.fstat(fd)
        command=["/usr/bin/unshare","--user","--map-root-user","--mount","--net","--pid","--fork",
                 "/bin/sh","-eu","-c",inner,"audit-replay","/work",prefix,runtime,"-I","-c",
                 nested_code,str(port),str(fd),str(st.st_dev),str(st.st_ino)]
        nested,distinct=observe_nested(command,outer)
    finally: os.close(fd)
facts={
 "uid_map":uid_ok,"pid_namespace":pid_ok,"network":net_ok,
 "outer_namespaces_distinct":all(outer[name]!=host_ns[name] for name in outer),
 "host_canary":path_hidden(host_canary) and not Path("/home/runner").exists(),
 "control_canaries_hidden":all(path_hidden(host_canary.parent/name)
                              for name in ("GITHUB_ENV","GITHUB_OUTPUT","GITHUB_PATH","GITHUB_STEP_SUMMARY")),
 "credential_environment":credential_ok,"docker_socket":socket_ok,
 "readonly_runtime":runtime_ok,"work_write":work_ok,"af_unix":af_unix,
 "host_fd_closed":fd_absent(host_fd,host_device,host_inode),
 "host_loopback_unreachable":loopback_absent(host_port),
 "host_unix_unreachable":unix_absent(host_unix),
 "nested_unshare":True,"nested_namespaces_distinct":distinct,
 "nested_cleanup":set(Path("/tmp").iterdir())==before_tmp,
 **nested,
}
print(json.dumps(facts,sort_keys=True))
"""

OUTER = r"""
set -eu
mount --make-rprivate /
root="$1"
runtime="$2"
prefix="$3"
host_uid="$4"
canary="$5"
probe_src="$6"
ip="$7"
# Loopback only in the newly created outer network namespace.
"$ip" link set dev lo up
mount -t tmpfs -o size=256m,nosuid,nodev tmpfs "$root"
mkdir -p "$root/work" "$root/tmp" "$root/probe" "$root/proc" "$root/dev"
chmod 1777 "$root/tmp"
for dir in /usr /bin /lib /lib64; do
  if test -L "$dir"; then
    ln -s "$(readlink "$dir")" "$root$dir"
  elif test -d "$dir"; then
    mkdir -p "$root$dir"
    mount --bind "$dir" "$root$dir"
    mount -o remount,bind,ro "$root$dir"
  fi
done
if test "$prefix" != "-"; then
  mkdir -p "$root$prefix"
  mount --bind "$prefix" "$root$prefix"
  mount -o remount,bind,ro "$root$prefix"
fi
touch "$root/dev/null" "$root/dev/urandom"
mount --bind /dev/null "$root/dev/null"
mount --bind /dev/urandom "$root/dev/urandom"
mount -t proc -o nosuid,nodev,noexec proc "$root/proc"
mount --bind "$probe_src" "$root/probe"
mount -o remount,bind,ro "$root/probe"
printf synthetic > "$root/work/source.txt"
shift 7
exec chroot "$root" "$runtime" -I /probe/child.py "$host_uid" "$canary" "$runtime" "$prefix" "$@"
"""


def namespace_command(unshare: Path, shell: Path, jail: Path, runtime: Path,
                      prefix: str, uid: int, canary: Path, probe_source: Path, ip: Path,
                      host_ns: dict[str,str], host_port: int, host_unix: Path,
                      fd_identity: tuple[int,int,int]) -> list[str]:
    require(uid > 0, "host privilege is forbidden")
    return [str(unshare), "--user", "--map-root-user", "--mount", "--net", "--pid", "--fork",
            str(shell), "-eu", "-c", OUTER, "probe-outer", str(jail), str(runtime), prefix,
            str(uid), str(canary), str(probe_source), str(ip), json.dumps(host_ns,sort_keys=True),
            str(host_port), str(host_unix), *(str(value) for value in fd_identity)]


def synthetic_limits() -> None:
    """Conservative synthetic process limits; not operational suite cgroup proof."""
    for kind, limit in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, 1024 * 1024),
                        (resource.RLIMIT_CPU, 15), (resource.RLIMIT_AS, 768 * 1024 * 1024),
                        (resource.RLIMIT_NOFILE, 64), (resource.RLIMIT_NPROC, 128)):
        current_soft, current_hard = resource.getrlimit(kind)
        cap = min(x for x in (limit, current_soft, current_hard) if x != resource.RLIM_INFINITY)
        resource.setrlimit(kind, (cap, cap))


def group_absent(pid: int) -> bool:
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def stop_group(process: subprocess.Popen, *, timeout: float = CLEANUP_TIMEOUT) -> bool:
    """One bounded kill/wait/absence check; returned False never authorizes anything."""
    deadline = time.monotonic() + timeout
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        return False
    try:
        process.wait(timeout=max(0.01, deadline-time.monotonic()))
    except (subprocess.TimeoutExpired, OSError):
        return False
    while time.monotonic() < deadline:
        if group_absent(process.pid):
            return True
        time.sleep(min(0.05, max(0, deadline-time.monotonic())))
    return group_absent(process.pid)


def capture_bounded(process: subprocess.Popen, *, limit: int = OUTPUT_LIMIT,
                    timeout: float = PROBE_TIMEOUT) -> tuple[bytes,bytes]:
    """Read both pipes incrementally, retaining no more than the aggregate bound."""
    out, err = bytearray(), bytearray()
    deadline = time.monotonic()+timeout
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ, out)
            selector.register(process.stderr, selectors.EVENT_READ, err)
            while selector.get_map():
                remaining=deadline-time.monotonic()
                if remaining<=0:
                    raise subprocess.TimeoutExpired("synthetic-only", timeout)
                for key,_ in selector.select(min(remaining,0.1)):
                    available=limit-len(out)-len(err)
                    chunk=os.read(key.fileobj.fileno(),min(1024,available+1))
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    key.data.extend(chunk[:available])
                    if len(chunk)>available:
                        raise ProbeFailure("outer","output-limit",exit_code=process.poll(),
                                           stdout=out,stderr=err,truncated=True)
        remaining=deadline-time.monotonic()
        if remaining<=0:
            raise subprocess.TimeoutExpired("synthetic-only",timeout)
        process.wait(timeout=remaining)
    except subprocess.TimeoutExpired:
        raise ProbeFailure("outer","timeout",exit_code=process.poll(),
                           stdout=out,stderr=err,truncated=True) from None
    except OSError:
        raise ProbeFailure("outer","unknown",exit_code=process.poll(),
                           stdout=out,stderr=err,truncated=True) from None
    return bytes(out),bytes(err)


def execute_fixed_probe(command: list[str]) -> subprocess.CompletedProcess:
    """Bound fixed synthetic process group, explicitly close pipes; no implicit Popen wait."""
    try:
        process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE,env=sanitized_environment(),close_fds=True,
                                 start_new_session=True,preexec_fn=synthetic_limits)
    except (OSError,subprocess.SubprocessError):
        raise ProbeFailure("prepare","executable") from None
    try:
        stdout,stderr=capture_bounded(process)
        if not group_absent(process.pid):
            raise ProbeFailure("outer","cleanup",exit_code=process.poll(),
                               stdout=stdout,stderr=stderr)
        return subprocess.CompletedProcess(command,process.returncode,stdout,stderr)
    except ProbeFailure as exc:
        exc.record["cleanup_proven"]=stop_group(process)
        exc.record["exit_code"]=process.poll()
        raise
    except (OSError,ValueError,subprocess.SubprocessError):
        cleaned=stop_group(process)
        raise ProbeFailure("outer","unknown",exit_code=process.poll(),
                           cleanup_proven=cleaned) from None
    finally:
        for stream in (process.stdout,process.stderr):
            if stream is not None:stream.close()


def _host_namespace_ids() -> dict[str,str]:
    return {name:os.readlink("/proc/self/ns/"+name) for name in ("user","pid","net","mnt")}


def _mounts_under(path: Path) -> bool:
    target = str(path)
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        mountpoint = line.split(" ")[4]
        if mountpoint == target or mountpoint.startswith(target+"/"):
            return True
    return False


def cleanup_synthetic_tree(root: Path, rm: Path) -> bool:
    """Do not recurse into a remaining mount; only remove this private synthetic path."""
    try:
        if (root.parent != Path("/tmp") or not root.name.startswith("skill378-v3-")
                or root.is_symlink() or _mounts_under(root)):
            return False
        process = subprocess.Popen([str(rm), "-rf", "--", str(root)],
                                   stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL,env=sanitized_environment(),
                                   close_fds=True,start_new_session=True)
        try:
            result = process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            stop_group(process)
            return False
        if not group_absent(process.pid):
            stop_group(process)
            return False
        return result == 0 and not root.exists() and not _mounts_under(root)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def synthetic_probe() -> tuple[dict[str,bool],dict]:
    """Observe fixed synthetic code only; no candidate source path accepted."""
    require(sys.platform == "linux" and os.geteuid() != 0 and sys.version_info[:2] == (3,12),
            "ordinary Linux Python 3.12 runner required")
    require(sha256(INNER.encode())==INNER_SHA256,"canonical replay shell differs")
    try:
        aux=protected_auxiliaries()
        unshare,shell,ip=aux["unshare"],aux["sh"],aux["ip"]
        runtime,prefix=runtime_python(sys.executable)
    except ToolFailure as exc:
        print(f"BLOCK: supervisor auxiliary {exc.name} check {exc.reason}", file=sys.stderr)
        raise ProbeFailure("prepare","executable") from None
    except (OSError, ValueError):
        raise ProbeFailure("prepare","executable") from None
    root=Path(tempfile.mkdtemp(prefix="skill378-v3-",dir="/tmp"))
    failure=None; result=None
    try:
        jail,probe=root/"jail",root/"trusted-probe"
        jail.mkdir();probe.mkdir()
        canary=root/"synthetic-host-control-file"
        canary.write_text("synthetic-only",encoding="utf-8")
        for name in CONTROL_CANARIES:
            (root/name).write_text("synthetic-only",encoding="utf-8")
        (probe/"child.py").write_text(CHILD,encoding="utf-8")
        (probe/"inner.sh").write_text(INNER,encoding="utf-8")
        (probe/"nested.py").write_text(NESTED,encoding="utf-8")
        host_unix=root/"host.sock"
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as unix_listener, socket.socket(socket.AF_INET,socket.SOCK_STREAM) as tcp_listener:
            unix_listener.bind(str(host_unix));unix_listener.listen(1)
            tcp_listener.bind(("127.0.0.1",0));tcp_listener.listen(1)
            port=tcp_listener.getsockname()[1]
            for address,family,listener in ((str(host_unix),socket.AF_UNIX,unix_listener),(("127.0.0.1",port),socket.AF_INET,tcp_listener)):
                with socket.socket(family,socket.SOCK_STREAM) as client:
                    client.settimeout(1);client.connect(address)
                    peer,_=listener.accept()
                    with peer:
                        client.sendall(b"ping")
                        require(peer.recv(4)==b"ping","originating socket positive control failed")
            fd=os.open(canary,os.O_RDONLY)
            try:
                os.set_inheritable(fd,True)
                info=os.fstat(fd)
                command=namespace_command(unshare,shell,jail,runtime,prefix,os.getuid(),canary,probe,ip,
                                          _host_namespace_ids(),port,host_unix,(fd,info.st_dev,info.st_ino))
                result=execute_fixed_probe(command)
            finally:
                os.close(fd)
        if result.returncode != 0 or result.stderr:
            raise failed_outer(result)
        try:
            facts=json.loads(result.stdout)
        except (UnicodeError,json.JSONDecodeError) as exc:
            raise ProbeFailure("outer","synthetic-test",exit_code=result.returncode,
                               stdout=result.stdout,stderr=result.stderr,cleanup_proven=True) from exc
        try:
            validate_probe_facts(facts)
        except ValueError:
            raise ProbeFailure("outer","synthetic-test",exit_code=result.returncode,
                               stdout=result.stdout,stderr=result.stderr,cleanup_proven=True) from None
        require(canary.read_text(encoding="utf-8")=="synthetic-only","host canary changed")
        require(all((root/name).read_text(encoding="utf-8")=="synthetic-only"
                    for name in CONTROL_CANARIES),"host control canary changed")
        require(not _mounts_under(root),"synthetic mounts remain visible to host")
        require(not any(jail.iterdir()),"synthetic jail contains host-visible residue")
        receipt={"stdout_sha256":sha256(result.stdout),"stderr_sha256":sha256(result.stderr),
                 "stdout_bytes":len(result.stdout),"stderr_bytes":len(result.stderr),
                 "stdout_utf8":result.stdout.decode("utf-8"),"stderr_utf8":result.stderr.decode("utf-8"),
                 "process_group_absent":True,"host_mounts_absent":True,"aggregate_cgroup_proven":False,
                 "canonical_inner_sha256":INNER_SHA256,"host_positive_controls":True}
    except ProbeFailure as exc:
        failure=exc
    except (OSError,ValueError,subprocess.SubprocessError):
        failure=ProbeFailure("outer" if result is not None else "prepare",
                             "synthetic-test" if result is not None else "prepare",
                             exit_code=result.returncode if result is not None else None,
                             stdout=result.stdout if result is not None else b"",
                             stderr=result.stderr if result is not None else b"",
                             cleanup_proven=True if result is not None else None)
    finally:
        host_clean=cleanup_synthetic_tree(root,aux["rm"])
    if failure is not None:
        # Scope: process group plus host-visible tree/mounts only, not cgroups or
        # undiscovered escaped descendants. Missing proof stays false.
        failure.record["cleanup_proven"]=failure.record["cleanup_proven"] is True and host_clean
        raise failure
    if not host_clean:
        raise ProbeFailure("outer","cleanup",exit_code=result.returncode,
                           stdout=result.stdout,stderr=result.stderr,cleanup_proven=False)
    receipt["temporary_directory_removed"]=True
    return facts,receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trusted-checkout", type=Path, required=True)
    parser.add_argument("--authority-sha", required=True)
    parser.add_argument("--expected-script-sha256", required=True)
    parser.add_argument("--execute-synthetic-only", action="store_true")
    args = parser.parse_args()
    try:
        require(args.execute_synthetic_only, "explicit synthetic-only execution required")
        require(DIGEST.fullmatch(args.expected_script_sha256) is not None, "expected script digest invalid")
        script_digest = sha256(Path(__file__).read_bytes())
        require(script_digest == args.expected_script_sha256, "script differs from externally reviewed bytes")
        try:
            require(sys.platform == "linux" and sys.implementation.name == "cpython"
                    and sys.version_info[:2] == (3, 12), "runtime version differs")
            runtime_python(sys.executable)
        except (OSError, ValueError):
            raise ProbeFailure("prepare", "executable") from None
        inventory = read_trusted_inventory(args.trusted_checkout, args.authority_sha, git=system_tool("git"))
        facts, receipt = synthetic_probe()
        print(json.dumps({"status": STATUS, "authority_sha": args.authority_sha,
                          "script_sha256": script_digest, "trusted_inventory": inventory,
                          "facts": facts, "receipt": receipt, "operational_authority": False, "candidate_executed": False},
                         indent=2, sort_keys=True))
        return 0
    except ToolFailure as exc:
        print(f"BLOCK: supervisor auxiliary {exc.name} check {exc.reason}", file=sys.stderr)
        failure=ProbeFailure("prepare","executable")
        print("BLOCK "+json.dumps(failure.record,sort_keys=True),file=sys.stderr)
        return 2
    except ProbeFailure as exc:
        print("BLOCK "+json.dumps(exc.record,sort_keys=True),file=sys.stderr)
        return 2
    except (OSError, ValueError, subprocess.SubprocessError):
        # Preparation or validation exception may include host paths; do not echo it.
        failure=ProbeFailure("prepare","prepare")
        print("BLOCK "+json.dumps(failure.record,sort_keys=True),file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
