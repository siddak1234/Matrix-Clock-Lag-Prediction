"""Environment snapshot written into every run.json (Phase 1 item 8.3)."""
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from importlib import metadata
from pathlib import Path

from . import procctl
from .config import BACKEND, ETCD_IMAGE, ON_MAC, REPO, TC_IMAGE


def _out(*cmd: str) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"error: {e!r}"


def code_hashes() -> dict:
    """sha256 of every harness source file, so a run.json identifies the code that
    produced it even before the harness is committed."""
    files = sorted(REPO.glob("harness/*.py")) + [REPO / "docker/tc/Dockerfile", REPO / "requirements.txt",
                                                 REPO / "proxy/delayproxy.go", REPO / "proxy/go.mod"]
    return {str(f.relative_to(REPO)): hashlib.sha256(f.read_bytes()).hexdigest()[:16]
            for f in files if f.exists()}


def power() -> dict:
    batt = _out("pmset", "-g", "batt")
    lpm = re.search(r"lowpowermode\s+(\d)", _out("pmset", "-g"))
    return {"source": "AC" if "AC Power" in batt else "battery" if "Battery Power" in batt else "unknown",
            "pmset_batt": " ".join(batt.split())[:160],
            "low_power_mode": int(lpm.group(1)) if lpm else None}


def other_containers(info: dict) -> dict:
    """Containers in the Docker VM that are not the harness's. Docker Desktop's own
    Kubernetes runs as containers that 'docker ps' hides but 'docker info' counts."""
    names = _out("docker", "ps", "--format", "{{.Names}}").split()
    harness = sum(1 for n in names if n.startswith("mclp-"))
    running = info.get("ContainersRunning")
    return {"docker_running": running, "harness_running": harness,
            "other_running": (running - harness) if isinstance(running, int) else None}


def update_settings() -> dict:
    """macOS automatic-install keys (1 = on), read without changing anything."""
    keys = ("AutomaticallyInstallMacOSUpdates", "CriticalUpdateInstall", "ConfigDataInstall")
    out = {}
    for k in keys:
        v = _out("defaults", "read", "/Library/Preferences/com.apple.SoftwareUpdate", k)
        out[k] = int(v) if v.strip().isdigit() else v
    return out


def linux_host(ver: dict) -> dict:
    """The Linux machine that runs both the harness and Docker Engine. 'ver' is the
    'docker version' output: containerd and runc belong to this host."""
    def field(text: str, *names: str) -> str | None:
        for name in names:
            m = re.search(rf"^\s*{re.escape(name)}:\s*(.+)$", text, re.M)
            if m:
                return m.group(1).strip()
        return None

    def read(path: str) -> str:
        try:
            return Path(path).read_text()
        except OSError as e:
            return f"error: {e!r}"

    lscpu = _out("env", "LC_ALL=C", "lscpu")
    cpuinfo = re.search(r"^model name\s*:\s*(.+)$", read("/proc/cpuinfo"), re.M)
    runtime = {c.get("Name"): c.get("Version") for c in ver.get("Server", {}).get("Components") or []}
    periodic = dict(re.findall(r'^APT::Periodic::(\S+) "([^"]*)";', _out("apt-config", "dump", "APT::Periodic"), re.M))
    pretty = re.search(r'^PRETTY_NAME="?([^"\n]*)"?$', read("/etc/os-release"), re.M)
    mem = re.search(r"^MemTotal:\s+(\d+) kB", read("/proc/meminfo"), re.M)
    units = ("apt-daily.timer", "apt-daily-upgrade.timer", "unattended-upgrades.service")
    return {"os": pretty.group(1) if pretty else None,
            "kernel": platform.release(),
            "arch": platform.machine(),
            "chip": field(lscpu, "Model name") or (cpuinfo.group(1).strip() if cpuinfo else None),
            "ncpu": os.cpu_count(),
            "threads_per_core": field(lscpu, "Thread(s) per core"),
            # arm64 hosts without a topology table say "cluster" where others say "socket"
            "cores_per_socket": field(lscpu, "Core(s) per socket", "Core(s) per cluster"),
            "sockets": field(lscpu, "Socket(s)"),
            "clusters": field(lscpu, "Cluster(s)"),
            "memsize": int(mem.group(1)) * 1024 if mem else None,
            "virtualization": _out("systemd-detect-virt"),
            "containerd": runtime.get("containerd"),
            "runc": runtime.get("runc"),
            # Automatic package updates (recorded, not enforced, like the macOS keys):
            # apt's own settings decide whether updates install; the units only run them.
            "auto_updates": {"apt_periodic": periodic,
                             "units": {u: _out("systemctl", "is-active", u) for u in units}}}


def software() -> dict:
    """Python, the pinned packages, the commit and the code fingerprint."""
    pkgs = {}
    for p in ("aiohttp", "numpy", "pandas", "pyarrow", "matplotlib",
              "scikit-learn", "scipy", "joblib", "threadpoolctl"):
        try:
            pkgs[p] = metadata.version(p)
        except metadata.PackageNotFoundError:
            pkgs[p] = None
    status = _out("git", "-C", str(REPO), "status", "--porcelain")
    return {"python": sys.version.split()[0],
            "packages": pkgs,
            "git": {"commit": _out("git", "-C", str(REPO), "rev-parse", "HEAD"),
                    "dirty": bool(status), "dirty_files": status.splitlines()[:20]},
            "code_sha256": code_hashes()}


def process_snapshot() -> dict:
    """The record for the process backend: one Linux host, no Docker. The keys the
    Docker record has are kept, empty where they do not apply."""
    lx = linux_host({})
    ncpu = procctl.usable_cpus()
    ncpu = int(ncpu) if ncpu == int(ncpu) else ncpu
    try:
        cpu_max = Path("/sys/fs/cgroup/cpu.max").read_text().strip()
    except OSError:
        cpu_max = None
    # A hosted notebook names its release and machine type in these variables.
    notebook = {k: os.environ[k] for k in ("COLAB_RELEASE_TAG", "COLAB_BACKEND_VERSION", "COLAB_GPU",
                                            "KAGGLE_KERNEL_RUN_TYPE", "KAGGLE_DOCKER_IMAGE")
                if k in os.environ}
    # A GitHub-hosted runner names its machine image and the job in these variables.
    runner = {k: os.environ[k] for k in ("ImageOS", "ImageVersion", "RUNNER_ENVIRONMENT",
                                          "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")
              if k in os.environ}
    try:  # the range the kernel picks outgoing ports from; the harness's fixed ports may lie inside it
        port_range = Path("/proc/sys/net/ipv4/ip_local_port_range").read_text().split()
    except OSError:
        port_range = None
    return {
        "linux": lx, "docker_desktop": None,
        "docker": {"engine": None, "api": None, "client": None},
        "containers": {"docker_running": None, "harness_running": None, "other_running": 0},
        "vm": {"ncpu": ncpu, "mem_total_bytes": lx["memsize"], "kernel": lx["kernel"],
               "cgroup_version": None, "cgroup_driver": None, "os": lx["os"]},
        "images": {"etcd": None, "tc_image": None, "tc_image_id": None},
        "backend": "process",
        "binaries": procctl.versions(),
        "host": {"cpus_online": os.cpu_count(), "cgroup_cpu_max": cpu_max, "notebook": notebook or None,
                 "runner": runner or None, "ip_local_port_range": port_range,
                 "gpu": _out("nvidia-smi", "-L") if notebook else None},
        **software(),
    }


def snapshot() -> dict:
    if BACKEND == "process":
        return process_snapshot()
    info = json.loads(_out("docker", "info", "--format", "{{json .}}") or "{}")
    ver = json.loads(_out("docker", "version", "--format", "{{json .}}") or "{}")
    # The record holds "mac" on the Mac and "linux" on a Linux host. "vm" is the
    # machine Docker's containers run on: the Docker Desktop VM, or the Linux host itself.
    if ON_MAC:
        host = {"mac": {"sw_vers": " ".join(_out("sw_vers").split()),
                        "chip": _out("sysctl", "-n", "machdep.cpu.brand_string"),
                        "ncpu": _out("sysctl", "-n", "hw.ncpu"),
                        "memsize": _out("sysctl", "-n", "hw.memsize"),
                        "power": power()},
                "docker_desktop": _out("defaults", "read", "/Applications/Docker.app/Contents/Info.plist",
                                       "CFBundleShortVersionString")}
    else:
        host = {"linux": linux_host(ver), "docker_desktop": None}
    return {
        **host,
        "docker": {"engine": ver.get("Server", {}).get("Version"),
                   "api": ver.get("Server", {}).get("ApiVersion"),
                   "client": ver.get("Client", {}).get("Version")},
        "containers": other_containers(info),
        **({"macos_auto_install": update_settings()} if ON_MAC else {}),
        "vm": {"ncpu": info.get("NCPU"), "mem_total_bytes": info.get("MemTotal"),
               "kernel": info.get("KernelVersion"), "cgroup_version": info.get("CgroupVersion"),
               "cgroup_driver": info.get("CgroupDriver"), "os": info.get("OperatingSystem")},
        "images": {"etcd": ETCD_IMAGE,
                   "tc_image": TC_IMAGE,
                   "tc_image_id": _out("docker", "image", "inspect", "-f", "{{.Id}}", TC_IMAGE)},
        **software(),
    }
