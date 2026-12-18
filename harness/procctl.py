"""The process backend: etcd members and the delay proxy as plain processes.

No Docker and no admin rights. What changes against the Docker backend:

  - each member is the etcd binary from the official v3.6.17 release, the same
    release as the container image (D2). Peer links stay plain HTTP, as in the
    Docker backend;
  - every member's outgoing peer connections go to its own forward port on the
    delay proxy (the standard HTTP_PROXY variable with a socks5:// address, set
    per process; etcd's peer transport honours it), and the load client reaches
    each member through the proxy's front port. So the proxy sits on every
    connection a member is an end of, and can delay all of one member's traffic
    in both directions (D6);
  - the collector reads each member on its real client port, which bypasses the
    proxy, so the fault never delays the read itself.

Peer URLs use this host's own non-loopback address: Go never proxies a request
for a loopback address. Client listeners stay on 127.0.0.1, so etcd's internal
JSON gateway, which dials the member's own client port, is never proxied.
"""
import errno
import json
import os
import shutil
import signal
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

from .config import (BIN_DIR, FORWARD_PORT, HOST_PORT, MEMBERS, PEER_PORT, PROXY_CONTROL_PORT,
                     REAL_CLIENT_PORT, WORK_DIR, host_ip)

PROXY = "delayproxy"
PIDS = WORK_DIR / "pids.json"
LOG_DIR = WORK_DIR / "logs"
CONTROL = f"http://127.0.0.1:{PROXY_CONTROL_PORT}"


def versions() -> dict:
    """What harness.procsetup installed."""
    try:
        return json.loads((BIN_DIR / "versions.json").read_text())
    except OSError:
        raise SystemExit("process backend not installed: run 'python3 -m harness.procsetup'") from None


def log_path(name: str) -> Path:
    return LOG_DIR / f"{name}.log"


def _start_time(pid: int) -> str | None:
    """A process's start time in clock ticks since boot (/proc/<pid>/stat field 22).
    With the pid it identifies one process, so a reused pid is never mistaken."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    return stat.rsplit(")", 1)[1].split()[19]


def pids() -> dict:
    try:
        return json.loads(PIDS.read_text())
    except (OSError, ValueError):
        return {}


def member_pid(member: str) -> int:
    return pids()[member]["pid"]


def member_args(member: str, token: str, snapshot_count: int, ip: str) -> list:
    initial = ",".join(f"{m}=http://{ip}:{PEER_PORT[m]}" for m in MEMBERS)
    client = f"http://127.0.0.1:{REAL_CLIENT_PORT[member]}"
    peer = f"http://{ip}:{PEER_PORT[member]}"
    return [
        str(BIN_DIR / "etcd"),
        "--name", member,
        "--data-dir", str(WORK_DIR / member),
        "--listen-client-urls", client,
        "--advertise-client-urls", client,
        "--listen-peer-urls", peer,
        "--initial-advertise-peer-urls", peer,
        "--initial-cluster", initial,
        "--initial-cluster-state", "new",
        "--initial-cluster-token", token,
        "--snapshot-count", str(snapshot_count),
    ]


def proxy_config(ip: str) -> dict:
    return {"control": f"127.0.0.1:{PROXY_CONTROL_PORT}",
            "members": {m: {"client_front": f"127.0.0.1:{HOST_PORT[m]}",
                            "client_real": f"127.0.0.1:{REAL_CLIENT_PORT[m]}",
                            "peer_real": f"{ip}:{PEER_PORT[m]}",
                            "forward": f"127.0.0.1:{FORWARD_PORT[m]}"} for m in MEMBERS}}


def _spawn(name: str, argv: list, env: dict) -> dict:
    with log_path(name).open("ab", buffering=0) as log:
        p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env,
                             cwd=str(WORK_DIR), start_new_session=True)
    return {"pid": p.pid, "start_time": _start_time(p.pid)}


# Requests to the proxy's control port never use proxy settings from the environment.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def proxy_state(timeout: float = 2.0) -> dict:
    with _OPENER.open(f"{CONTROL}/state", timeout=timeout) as r:
        return json.loads(r.read())


def fixed_ports(ip: str) -> list:
    """Every address the proxy and the members listen on."""
    return ([("127.0.0.1", PROXY_CONTROL_PORT)]
            + [("127.0.0.1", port[m]) for port in (HOST_PORT, FORWARD_PORT, REAL_CLIENT_PORT) for m in MEMBERS]
            + [(ip, PEER_PORT[m]) for m in MEMBERS])


def ports_in_use(ip: str) -> list:
    """The fixed ports that cannot be bound right now. The test binds the way Go's
    listeners do (SO_REUSEADDR), so a closed connection still in TIME_WAIT is not counted."""
    busy = []
    for addr in fixed_ports(ip):
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(addr)
            except OSError as e:
                if e.errno != errno.EADDRINUSE:
                    raise
                busy.append(addr[1])
    return busy


def wait_ports_free(ip: str, timeout_s: float = 10.0) -> float:
    """Wait until every fixed port can be bound; return the seconds waited. A member or
    proxy that cannot bind exits at once, so a start never begins on a held port."""
    t0 = time.monotonic()
    while True:
        busy = ports_in_use(ip)
        if not busy:
            return round(time.monotonic() - t0, 3)
        if time.monotonic() - t0 > timeout_s:
            raise RuntimeError(f"ports still in use after {timeout_s:g} s: {busy}")
        time.sleep(0.02)


def _log_tail(name: str, limit: int = 600) -> str:
    try:
        return log_path(name).read_text(errors="replace")[-limit:].strip() or "<empty log>"
    except OSError:
        return "<no log>"


def start(token: str, snapshot_count: int) -> dict:
    """Fresh proxy and cluster. The caller has already run teardown()."""
    versions()
    ip = host_ip()
    port_wait_s = wait_ports_free(ip)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(exist_ok=True)
    cfg_path = WORK_DIR / "delayproxy.json"
    cfg_path.write_text(json.dumps(proxy_config(ip), indent=1))
    base_env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp")}
    started = {PROXY: _spawn(PROXY, [str(BIN_DIR / "delayproxy"), str(cfg_path)], base_env)}
    PIDS.write_text(json.dumps(started))
    deadline = time.monotonic() + 10
    while True:
        try:
            proxy_state(0.5)
            break
        except OSError:
            # The error carries the proxy's own log: teardown removes the log files.
            if not _alive(started[PROXY]["pid"]):
                raise RuntimeError(f"delay proxy exited at start: {_log_tail(PROXY)}") from None
            if time.monotonic() > deadline:
                raise RuntimeError(f"delay proxy not answering: {_log_tail(PROXY)}") from None
            time.sleep(0.05)
    args = {}
    for m in MEMBERS:
        args[m] = member_args(m, token, snapshot_count, ip)
        # Each member sends its outgoing peer connections to its own forward port.
        env = {**base_env, "HTTP_PROXY": f"socks5://127.0.0.1:{FORWARD_PORT[m]}"}
        started[m] = _spawn(m, args[m], env)
        PIDS.write_text(json.dumps(started))
    return {"etcd_args": args, "host_ip": ip, "pids": {k: v["pid"] for k, v in started.items()},
            "port_wait_s": port_wait_s}


def teardown() -> list:
    """Kill every process this backend started and remove its working files. Like
    'docker rm -f': every run starts a fresh cluster (D4), so nothing is shut down
    gracefully (three members stopping together would each wait to hand over
    leadership)."""
    found = pids()
    live = {n: p["pid"] for n, p in found.items()
            if p.get("start_time") and _start_time(p["pid"]) == p["start_time"]}
    for pid in live.values():
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 10
    while live and time.monotonic() < deadline:
        # A killed child stays as a zombie until its parent collects it. It counts as
        # gone once none of its threads is left (see _alive).
        live = {n: pid for n, pid in live.items() if _alive(pid)}
        if live:
            time.sleep(0.02)
    if live:
        raise RuntimeError(f"processes still running after SIGKILL: {live}")
    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR, ignore_errors=True)
    return sorted(found)


def _alive(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except OSError:
        return False
    if state != "Z":
        return True
    # The main thread of a killed process turns into a zombie while its other threads
    # are still exiting, and those threads keep its listening sockets open. The process
    # is gone only when no other thread is left.
    try:
        if len(os.listdir(f"/proc/{pid}/task")) > 1:
            return True
    except OSError:
        return False
    try:
        os.waitpid(pid, os.WNOHANG)  # collect it if it is this process's child
    except ChildProcessError:
        pass
    return False


def _readback(state: dict, member: str) -> dict:
    ms = {m: state["members"][m]["delay_ms"] for m in MEMBERS}
    return {"delay_ms": ms[member], "other_members_ms": {m: v for m, v in ms.items() if m != member},
            "conns_open": state["members"][member]["conns_open"],
            "queue_full": state["queue_full"], "refused": state["refused"],
            "dial_failures": state["dial_failures"], "accept_errors": state["accept_errors"],
            "threads": state["threads"], "late_max_us": state["late_max_us"],
            "late_edges_us": state["late_edges_us"], "late_counts": state["late_counts"]}


def set_delay(member: str, ms: float) -> dict:
    """Set one member's delay (ms, each direction) and return the proxy's own state."""
    req = urllib.request.Request(f"{CONTROL}/delay?member={member}&ms={ms}", data=b"", method="POST")
    with _OPENER.open(req, timeout=2.0) as r:
        return {"proxy": _readback(json.loads(r.read()), member)}


def show(member: str) -> dict:
    return {"proxy": _readback(proxy_state(), member)}


def usable_cpus() -> float:
    """CPUs this process can really use: the CPUs it may run on, capped by the
    container's CPU-time limit where one is set (cgroup v2 cpu.max, or v1 quota)."""
    n = float(len(os.sched_getaffinity(0)))
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            n = min(n, int(quota) / int(period))
    except (OSError, ValueError):
        try:
            quota = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us").read_text())
            period = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read_text())
            if quota > 0:
                n = min(n, quota / period)
        except (OSError, ValueError):
            pass
    return n


def cpu_ns(pid: int) -> int:
    """CPU time a process has used, all threads, user plus system (ns)."""
    f = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(f[11]) + int(f[12])) * 1_000_000_000 // os.sysconf("SC_CLK_TCK")


def host_cpu_ticks() -> dict:
    """The host's CPU time by state since boot (/proc/stat, clock ticks). 'steal' is
    time this virtual machine wanted to run but the host gave to another."""
    f = Path("/proc/stat").read_text().splitlines()[0].split()
    names = ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal")
    return dict(zip(names, map(int, f[1:9])))
