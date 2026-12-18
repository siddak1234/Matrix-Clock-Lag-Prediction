"""Install what the process backend needs, with no admin rights (standard library only).

Usage: python3 -m harness.procsetup

  1. etcd: the official release archive, checked against the pinned sha256.
  2. Go: the official toolchain archive, checked the same way; used only to build.
  3. The delay proxy: built from proxy/delayproxy.go (standard library only, so the
     build downloads nothing).

Everything lands in .bin/ (git-ignored). .bin/versions.json records what was
installed; every run.json copies it.
"""
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

from .config import BIN_DIR, ETCD_RELEASE, ETCD_VERSION, GO_RELEASE, REPO

# The project's release page, then its own mirror; either file must match the pinned sha256.
ETCD_URLS = ("https://github.com/etcd-io/etcd/releases/download/{version}/{name}",
             "https://storage.googleapis.com/etcd/{version}/{name}")
GO_URL = "https://go.dev/dl/{name}"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _download(url: str, tmp: Path) -> None:
    """curl where it exists: it gives up on a stalled transfer and retries (a plain
    urllib read was seen to hang part-way through a release download). Otherwise
    urllib, with a short timeout on every read."""
    if shutil.which("curl"):
        r = subprocess.run(["curl", "-fsSL", "--retry", "3", "--retry-all-errors", "--connect-timeout", "20",
                            "--speed-limit", "20000", "--speed-time", "20", "-o", str(tmp), url])
        if r.returncode != 0:
            raise OSError(f"curl exit {r.returncode}")
        return
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as r, tmp.open("wb") as f:
                shutil.copyfileobj(r, f)
            return
        except OSError as e:
            last = e
            print(f"download attempt {attempt + 1} failed: {e!r}", flush=True)
    raise OSError(f"urllib: {last!r}")


def fetch(urls, dest: Path, want: str) -> None:
    """Download from the first address that works; the file must match the pinned sha256."""
    if dest.exists() and sha256(dest) == want:
        return
    tmp = dest.with_suffix(dest.suffix + ".part")
    for url in [urls] if isinstance(urls, str) else urls:
        print(f"downloading {url}", flush=True)
        try:
            _download(url, tmp)
        except OSError as e:
            print(f"download failed ({e}): {url}", flush=True)
            continue
        got = sha256(tmp)
        if got != want:
            tmp.unlink()
            sys.exit(f"sha256 mismatch for {url}: got {got}, pinned {want}")
        tmp.rename(dest)
        return
    sys.exit(f"download failed: {dest.name}")


def main() -> None:
    if sys.platform != "linux":
        sys.exit("the process backend is Linux only")
    arch = platform.machine()
    if arch not in ETCD_RELEASE:
        sys.exit(f"no pinned release for architecture {arch}")
    BIN_DIR.mkdir(exist_ok=True)
    dl = BIN_DIR / "downloads"
    dl.mkdir(exist_ok=True)

    name, want = ETCD_RELEASE[arch]
    fetch([u.format(version=ETCD_VERSION, name=name) for u in ETCD_URLS], dl / name, want)
    # Written beside the target and renamed over it: a binary that is still running
    # (a member left by a killed run) cannot be overwritten in place.
    with tarfile.open(dl / name) as t:
        member = next(m for m in t.getmembers() if m.name.endswith("/etcd") and m.isfile())
        with t.extractfile(member) as src, (BIN_DIR / "etcd.new").open("wb") as out:
            shutil.copyfileobj(src, out)
    (BIN_DIR / "etcd.new").chmod(0o755)
    os.replace(BIN_DIR / "etcd.new", BIN_DIR / "etcd")
    etcd_version = subprocess.run([str(BIN_DIR / "etcd"), "--version"], capture_output=True,
                                  text=True, check=True).stdout.strip()

    go_name, go_want = GO_RELEASE[arch]
    fetch(GO_URL.format(name=go_name), dl / go_name, go_want)
    go_root = BIN_DIR / "go"
    if not go_root.exists():
        print("unpacking Go", flush=True)
        tmp = BIN_DIR / "go.unpacking"  # renamed into place only when complete
        shutil.rmtree(tmp, ignore_errors=True)
        with tarfile.open(dl / go_name) as t:
            t.extractall(tmp)  # the archive's top folder is 'go'
        (tmp / "go").rename(go_root)
        shutil.rmtree(tmp, ignore_errors=True)
    env = {"PATH": f"{go_root / 'bin'}:{os.environ.get('PATH', '/usr/bin:/bin')}",
           "HOME": os.environ.get("HOME", "/tmp"), "GOROOT": str(go_root),
           "GOCACHE": str(BIN_DIR / "gocache"), "GOPATH": str(BIN_DIR / "gopath"),
           "GOTOOLCHAIN": "local", "GOFLAGS": "-mod=mod", "CGO_ENABLED": "0", "GOPROXY": "off"}
    print("building the delay proxy", flush=True)
    # -trimpath and -buildvcs=false keep folder names and git state out of the
    # binary, so the same source and toolchain always give the same sha256.
    for cmd in (["go", "vet", "."],
                ["go", "build", "-trimpath", "-buildvcs=false", "-o", str(BIN_DIR / "delayproxy.new"), "."]):
        r = subprocess.run(cmd, cwd=str(REPO / "proxy"), env=env, capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit(f"{' '.join(cmd)} failed:\n{r.stdout}{r.stderr}")
    os.replace(BIN_DIR / "delayproxy.new", BIN_DIR / "delayproxy")
    go_version = subprocess.run(["go", "version"], env=env, capture_output=True, text=True).stdout.strip()

    versions = {
        "arch": arch,
        "etcd": {"release": ETCD_VERSION, "archive": name, "archive_sha256": want,
                 "binary_sha256": sha256(BIN_DIR / "etcd"), "version_output": etcd_version},
        "go": {"archive": go_name, "archive_sha256": go_want, "version_output": go_version},
        "delayproxy": {"binary_sha256": sha256(BIN_DIR / "delayproxy"),
                       "source_sha256": sha256(REPO / "proxy" / "delayproxy.go")},
    }
    (BIN_DIR / "versions.json").write_text(json.dumps(versions, indent=1))
    print(json.dumps(versions, indent=1))


if __name__ == "__main__":
    main()
