"""Environment snapshot written into every run.json (Phase 1 item 8.3)."""
import hashlib
import json
import re
import subprocess
import sys
from importlib import metadata

from .config import ETCD_IMAGE, REPO, TC_IMAGE


def _out(*cmd: str) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"error: {e!r}"


def code_hashes() -> dict:
    """sha256 of every harness source file, so a run.json identifies the code that
    produced it even before the harness is committed."""
    files = sorted(REPO.glob("harness/*.py")) + [REPO / "docker/tc/Dockerfile", REPO / "requirements.txt"]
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


def snapshot() -> dict:
    info = json.loads(_out("docker", "info", "--format", "{{json .}}") or "{}")
    ver = json.loads(_out("docker", "version", "--format", "{{json .}}") or "{}")
    pkgs = {}
    for p in ("aiohttp", "numpy", "pandas", "pyarrow", "matplotlib",
              "scikit-learn", "scipy", "joblib", "threadpoolctl"):
        try:
            pkgs[p] = metadata.version(p)
        except metadata.PackageNotFoundError:
            pkgs[p] = None
    status = _out("git", "-C", str(REPO), "status", "--porcelain")
    return {
        "mac": {"sw_vers": " ".join(_out("sw_vers").split()),
                "chip": _out("sysctl", "-n", "machdep.cpu.brand_string"),
                "ncpu": _out("sysctl", "-n", "hw.ncpu"),
                "memsize": _out("sysctl", "-n", "hw.memsize"),
                "power": power()},
        "docker_desktop": _out("defaults", "read", "/Applications/Docker.app/Contents/Info.plist",
                               "CFBundleShortVersionString"),
        "docker": {"engine": ver.get("Server", {}).get("Version"),
                   "api": ver.get("Server", {}).get("ApiVersion"),
                   "client": ver.get("Client", {}).get("Version")},
        "containers": other_containers(info),
        "macos_auto_install": update_settings(),
        "vm": {"ncpu": info.get("NCPU"), "mem_total_bytes": info.get("MemTotal"),
               "kernel": info.get("KernelVersion"), "cgroup_version": info.get("CgroupVersion"),
               "cgroup_driver": info.get("CgroupDriver"), "os": info.get("OperatingSystem")},
        "images": {"etcd": ETCD_IMAGE,
                   "tc_image": TC_IMAGE,
                   "tc_image_id": _out("docker", "image", "inspect", "-f", "{{.Id}}", TC_IMAGE)},
        "python": sys.version.split()[0],
        "packages": pkgs,
        "git": {"commit": _out("git", "-C", str(REPO), "rev-parse", "HEAD"),
                "dirty": bool(status), "dirty_files": status.splitlines()[:20]},
        "code_sha256": code_hashes(),
    }
