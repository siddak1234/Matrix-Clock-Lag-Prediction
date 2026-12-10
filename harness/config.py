"""Fixed settings for the harness (docs/phases.md, Phase 1).

Versions, digests and etcd/Docker behaviour were checked against primary
sources on 9 Dec 2026; see docs/phase-1-sources.md.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DATA_DIR = REPO / "data"  # git-ignored: run data never goes into the public repo (D7)

# D2: etcd v3.6.17 from the primary registry, pinned by its index digest.
ETCD_IMAGE = ("gcr.io/etcd-development/etcd:v3.6.17"
              "@sha256:f84fa13db51b1458a5a51d7eb3fa303c179dd28f5d337935418a5bae4a305e5f")
# D8: tc + ping helper, built from docker/tc/Dockerfile (Alpine 3.25 + iproute2-tc).
TC_IMAGE = "mclp-tc:1"

# Docker Desktop's engine socket (the desktop-linux context).
DOCKER_SOCK = Path.home() / ".docker" / "run" / "docker.sock"

PREFIX = "mclp-"
NETWORK = PREFIX + "net"
SUBNET = "172.28.0.0/24"
MEMBERS = ("etcd1", "etcd2", "etcd3")
MEMBER_IP = {"etcd1": "172.28.0.11", "etcd2": "172.28.0.12", "etcd3": "172.28.0.13"}
PINGER_IP = "172.28.0.20"
# Client ports published on the Mac, bound to 127.0.0.1 only (D3: harness runs on the Mac).
HOST_PORT = {"etcd1": 23791, "etcd2": 23792, "etcd3": 23793}

TC_HOST = PREFIX + "tc-host"  # helper in the Docker VM's own network namespace
PINGER = PREFIX + "pinger"    # helper that pings each member once a second

# etcd settings left at their defaults, recorded in run.json (values from the
# v3.6.17 source and docs).
ETCD_DEFAULTS = {
    "heartbeat-interval": "100ms",
    "election-timeout": "1000ms",
    "warning-apply-duration": "100ms",
    "log-format": "json",
    "log-level": "info",
}


def cname(member: str) -> str:
    """Container name of a member."""
    return PREFIX + member


def tc_helper(member: str) -> str:
    """Helper container that shares a member's network namespace."""
    return f"{PREFIX}tc-{member}"


def client_url(member: str, path: str) -> str:
    return f"http://127.0.0.1:{HOST_PORT[member]}{path}"
