"""Start and stop a fresh 3-member etcd cluster and its helpers (D4).

Docker backend: each member runs the official image, which is distroless: it has
no shell and no entrypoint, so the container command starts with /usr/local/bin/etcd.
Process backend: see procctl.py.
"""
import time

from . import procctl
from .config import (BACKEND, ETCD_IMAGE, HOST_PORT, MEMBER_IP, MEMBERS, NETWORK, PINGER,
                     PINGER_IP, PREFIX, SUBNET, TC_HOST, TC_IMAGE, client_url, cname,
                     tc_helper)
from .dockerctl import docker, http_get, parse_metrics


def member_args(member: str, token: str, snapshot_count: int) -> list:
    initial = ",".join(f"{m}=http://{MEMBER_IP[m]}:2380" for m in MEMBERS)
    return [
        "/usr/local/bin/etcd",
        "--name", member,
        "--data-dir", "/var/lib/etcd/data",
        "--listen-client-urls", "http://0.0.0.0:2379",
        "--advertise-client-urls", f"http://{MEMBER_IP[member]}:2379",
        "--listen-peer-urls", "http://0.0.0.0:2380",
        "--initial-advertise-peer-urls", f"http://{MEMBER_IP[member]}:2380",
        "--initial-cluster", initial,
        "--initial-cluster-state", "new",
        "--initial-cluster-token", token,
        "--snapshot-count", str(snapshot_count),
    ]


def teardown() -> list:
    """Remove every harness container and the network. Helpers that share a
    member's network namespace go first."""
    if BACKEND == "process":
        return procctl.teardown()
    names = [n for n in docker("ps", "-a", "--format", "{{.Names}}").stdout.split()
             if n.startswith(PREFIX)]
    helpers = [n for n in names if n.startswith(PREFIX + "tc-") or n == PINGER]
    members = [n for n in names if n not in helpers]
    if helpers:
        docker("rm", "-f", *helpers, check=False)
    if members:
        docker("rm", "-f", *members, check=False)
    if NETWORK in docker("network", "ls", "--format", "{{.Name}}").stdout.split():
        docker("network", "rm", NETWORK, check=False)
    return names


def leader() -> str | None:
    for m in MEMBERS:
        try:
            v = parse_metrics(http_get(client_url(m, "/metrics"), 2), {"etcd_server_is_leader"})
        except OSError:
            continue
        if v.get("etcd_server_is_leader") == 1.0:
            return m
    return None


def wait_ready(timeout_s: float = 60) -> float:
    """Wait until all members report healthy and exactly one is leader.
    Returns seconds waited."""
    start = time.monotonic()
    while time.monotonic() - start < timeout_s:
        try:
            leaders = 0
            for m in MEMBERS:
                health = http_get(client_url(m, "/health"), 1).replace(" ", "")
                if '"health":"true"' not in health:
                    raise RuntimeError(health)
                v = parse_metrics(http_get(client_url(m, "/metrics"), 2), {"etcd_server_is_leader"})
                leaders += int(v.get("etcd_server_is_leader", 0))
            if leaders == 1:
                return time.monotonic() - start
        except (OSError, RuntimeError):
            pass
        time.sleep(0.25)
    raise RuntimeError(f"cluster not ready within {timeout_s} s")


def start_helpers() -> None:
    for m in MEMBERS:
        docker("run", "-d", "--name", tc_helper(m), "--network", f"container:{cname(m)}",
               "--cap-add", "NET_ADMIN", TC_IMAGE)
    docker("run", "-d", "--name", TC_HOST, "--network", "host", "--cap-add", "NET_ADMIN", TC_IMAGE)
    docker("run", "-d", "--name", PINGER, "--network", NETWORK, "--ip", PINGER_IP, TC_IMAGE)


def start(token: str, snapshot_count: int, baseline_cpus: float, helpers: bool = True) -> dict:
    """Fresh cluster. Returns timings and each member's etcd command line."""
    t = time.monotonic()
    teardown()
    t_teardown = time.monotonic() - t
    if BACKEND == "process":
        info = procctl.start(token, snapshot_count)
        waited = wait_ready()
        return {**info, "baseline_cpus": None,
                "seconds": {"teardown_before": round(t_teardown, 2), "ready_wait": round(waited, 2),
                            "total_start": round(time.monotonic() - t, 2)}}
    docker("network", "create", "--subnet", SUBNET, NETWORK)
    args = {}
    for m in MEMBERS:
        args[m] = member_args(m, token, snapshot_count)
        docker("run", "-d", "--name", cname(m), "--network", NETWORK, "--ip", MEMBER_IP[m],
               "-p", f"127.0.0.1:{HOST_PORT[m]}:2379", "--cpus", f"{baseline_cpus:.2f}",
               ETCD_IMAGE, *args[m])
    waited = wait_ready()
    if helpers:
        start_helpers()
    return {"etcd_args": args, "baseline_cpus": baseline_cpus,
            "seconds": {"teardown_before": round(t_teardown, 2), "ready_wait": round(waited, 2),
                        "total_start": round(time.monotonic() - t, 2)}}
