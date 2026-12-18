"""Fixed settings for the harness (docs/phases.md, Phase 1).

Versions, digests and etcd/Docker behaviour were checked against primary
sources on 9 Dec 2026; see docs/phase-1-sources.md.
"""
import os
import socket
import sys
from pathlib import Path

# The harness runs on the Mac (Docker Desktop) or on a Linux host (Docker Engine).
ON_MAC = sys.platform == "darwin"

# How the cluster runs and how the delay is injected:
#   docker   etcd in containers, delay by netem (D1, D6): the Mac, or a Linux host with Docker.
#   process  etcd as plain processes, delay by proxy/delayproxy.go: no Docker and no
#            admin rights, for hosts such as a hosted notebook. Linux only.
BACKEND = os.environ.get("MCLP_BACKEND") or "docker"  # unset or empty: docker
if BACKEND not in ("docker", "process"):
    raise SystemExit(f"MCLP_BACKEND must be docker or process, not {BACKEND!r}")

REPO = Path(__file__).resolve().parents[1]
DATA_DIR = REPO / "data"  # git-ignored: run data never goes into the public repo (D7)

# D2: etcd v3.6.17 from the primary registry, pinned by its index digest.
ETCD_IMAGE = ("gcr.io/etcd-development/etcd:v3.6.17"
              "@sha256:f84fa13db51b1458a5a51d7eb3fa303c179dd28f5d337935418a5bae4a305e5f")
# D8: tc + ping helper, built from docker/tc/Dockerfile (Alpine 3.25 + iproute2-tc).
TC_IMAGE = "mclp-tc:1"

# The engine socket: Docker Desktop's (the desktop-linux context) on the Mac,
# Docker Engine's on a Linux host.
DOCKER_SOCK = (Path.home() / ".docker" / "run" / "docker.sock") if ON_MAC else Path("/var/run/docker.sock")

PREFIX = "mclp-"
NETWORK = PREFIX + "net"
SUBNET = "172.28.0.0/24"
MEMBERS = ("etcd1", "etcd2", "etcd3")
MEMBER_IP = {"etcd1": "172.28.0.11", "etcd2": "172.28.0.12", "etcd3": "172.28.0.13"}
PINGER_IP = "172.28.0.20"
# Client ports published on the machine that runs the harness, bound to 127.0.0.1
# only (D3: harness and cluster share one machine and one clock).
HOST_PORT = {"etcd1": 23791, "etcd2": 23792, "etcd3": 23793}

TC_HOST = PREFIX + "tc-host"  # helper in the Docker host's own network namespace (the Docker VM on the Mac)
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


# --- Process backend -------------------------------------------------------
# Binaries, installed by 'python3 -m harness.procsetup' (git-ignored).
BIN_DIR = REPO / ".bin"
# Per-run working files: member data directories, live logs, the proxy's config.
WORK_DIR = DATA_DIR / ".proc"
# The same etcd release as the image above (D2), from the project's release page.
# sha256 values are from that release's SHA256SUMS file (read 15 Dec 2026).
ETCD_VERSION = "v3.6.17"
ETCD_RELEASE = {
    "x86_64": ("etcd-v3.6.17-linux-amd64.tar.gz",
               "5c6365e03d0c81f605458f3f9a115f6daaebca08d1fb42d3ab0f1a38fd30909c"),
    "aarch64": ("etcd-v3.6.17-linux-arm64.tar.gz",
                "cb49ad3c3a722957c8ddfd77870539f7db89d00c2a970c014dead2cb62792814"),
}
# The Go toolchain that builds the delay proxy; sha256 values from go.dev/dl (15 Dec 2026).
GO_RELEASE = {
    "x86_64": ("go1.27.5.linux-amd64.tar.gz",
               "174b28eaedab04ef98bf14ee72d24122d14f66fcde618c76028b61d9f88fff91"),
    "aarch64": ("go1.27.5.linux-arm64.tar.gz",
                "6646f0fca41f88090aef3ebbfc2b93a80b33c329f16f8a140302809eea0ebbdb"),
}
# Ports. The load client uses HOST_PORT in both backends; in the process backend
# those are the proxy's front ports. The collector reads each member on its real
# client port, a path the delay never touches.
REAL_CLIENT_PORT = {"etcd1": 23811, "etcd2": 23812, "etcd3": 23813}
PEER_PORT = {"etcd1": 23801, "etcd2": 23802, "etcd3": 23803}
FORWARD_PORT = {"etcd1": 23821, "etcd2": 23822, "etcd3": 23823}
PROXY_CONTROL_PORT = 23800


def host_ip() -> str:
    """This host's own non-loopback IPv4 address. Members' peer URLs use it because
    Go never sends a request for a loopback address through a proxy, and each
    member's outgoing peer traffic has to pass through the delay proxy. Connecting
    a UDP socket sends nothing; it only makes the kernel choose the source address."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        ip = s.getsockname()[0]
    except OSError:
        ip = socket.gethostbyname(socket.gethostname())
    finally:
        s.close()
    if ip.startswith("127."):
        raise RuntimeError("the process backend needs a non-loopback IPv4 address on this host")
    return ip


def real_client_url(member: str, path: str) -> str:
    """A member's own client listener (process backend), bypassing the delay proxy."""
    return f"http://127.0.0.1:{REAL_CLIENT_PORT[member]}{path}"


def cname(member: str) -> str:
    """Container name of a member."""
    return PREFIX + member


def tc_helper(member: str) -> str:
    """Helper container that shares a member's network namespace."""
    return f"{PREFIX}tc-{member}"


def client_url(member: str, path: str) -> str:
    return f"http://127.0.0.1:{HOST_PORT[member]}{path}"
