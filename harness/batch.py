"""Run one batch of a pre-registered schedule, unattended.

Usage: .venv/bin/python -m harness.batch <schedule.json> <batch>   e.g. harness/schedules/phase2.json A

Before the batch it refuses to start unless the environment matches the pins.
The first real batch of a phase stores a reference (data-producing code hashes,
the commit, the host build and Docker versions) in data/<schedule>/reference.json;
every later batch and run must match it. After each run it judges the run on
harness and environment health only (never on gap, latency or lead values),
reruns an invalid run once with the same seed, and prints one verdict line.
A stopped or interrupted batch resumes where it left off: slots with a valid run
are skipped, and an interrupted run (folder without a log record) counts as an
invalid attempt.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import envinfo
from .config import BACKEND, DATA_DIR, ON_MAC, REPO

# Files whose code produces run data. Their hashes must not change within a phase.
# Each backend lists only what it runs: the tc image for Docker, the process
# control module and the delay proxy for the process backend.
DATA_FILES = ["harness/run.py", "harness/client.py", "harness/collector.py", "harness/cluster.py",
              "harness/faults.py", "harness/config.py", "harness/dockerctl.py", "harness/envinfo.py",
              *(["harness/procctl.py", "proxy/delayproxy.go"] if BACKEND == "process"
                else ["docker/tc/Dockerfile"]),
              "requirements.txt"]
# Environment pins. Mac: Phase 1 (D1) and the approved Phase 2 prerequisites.
# Linux host: Docker Engine on the host and no Docker Desktop; ncpu and
# mem_total_bytes are what 'docker info' reports there, and stay None (so real
# batches refuse to start) until they are set from that host's Phase 1 checks.
# Process backend: no Docker at all. Only the CPU count is pinned (memory differs by
# a few MB between otherwise equal hosted machines); the kernel, the CPU model and
# both binaries are held by the phase reference instead (host_build).
PINS = {"mac": {"docker_desktop": "4.65.0", "engine": "29.2.1", "ncpu": 8, "mem_total_bytes": 8217341952},
        "linux": {"docker_desktop": None, "engine": "29.2.1", "ncpu": None, "mem_total_bytes": None},
        "process": {"docker_desktop": None, "engine": None, "ncpu": None, "mem_total_bytes": None}}
PINNED = PINS["process" if BACKEND == "process" else "mac" if ON_MAC else "linux"]
MAX_SEND_LAG_MS = 100.0    # a client stall this long could fake impact (P13, pinned before any Phase 2 run)
LATE_SEND_MS, LATE_PER_WINDOW = 10.0, 100  # P13: >=100 sends over 10 ms late in any 10 s window = client stall
MAX_ATTEMPTS_PER_SLOT = 2  # first run plus one rerun (P13)
MAX_INVALID_PER_BATCH = 3  # P13


def host_build(env: dict) -> str | None:
    """What must not change within a phase: the macOS build, or on Linux the kernel
    release with the containerd and runc versions (on the Mac the Docker Desktop
    version fixes the VM kernel and both runtimes)."""
    if env.get("backend") == "process":
        lx, b = env["linux"], env["binaries"]
        return (f"{lx['kernel']} | {lx['chip']} | {env['vm']['ncpu']} CPUs"
                f" | etcd {b['etcd']['binary_sha256'][:16]} | delayproxy {b['delayproxy']['binary_sha256'][:16]}")
    if "mac" not in env:
        lx = env["linux"]
        return f"{lx['kernel']} containerd {lx['containerd']} runc {lx['runc']}"
    m = re.search(r"BuildVersion:\s*(\S+)", env["mac"]["sw_vers"])
    return m.group(1) if m else None


def environment_problems(env: dict) -> list:
    p = []
    if "mac" in env:  # power rules apply to the laptop only
        pw = env["mac"]["power"]
        if pw["source"] != "AC":
            p.append(f"power is {pw['source']}")
        if pw["low_power_mode"] != 0:
            p.append("Low Power Mode is on")
    if env["docker_desktop"] != PINNED["docker_desktop"]:
        p.append(f"Docker Desktop {env['docker_desktop']}")
    if env["docker"]["engine"] != PINNED["engine"]:
        p.append(f"Engine {env['docker']['engine']}")
    if env.get("backend") == "process":
        if PINNED["ncpu"] is None:
            p.append("this host's size is not pinned yet (harness/batch.py PINS)")
        elif env["vm"]["ncpu"] != PINNED["ncpu"]:
            p.append(f"host has {env['vm']['ncpu']} CPUs")
    elif PINNED["ncpu"] is None or PINNED["mem_total_bytes"] is None:
        p.append("this host's size is not pinned yet (harness/batch.py PINS)")
    elif env["vm"]["ncpu"] != PINNED["ncpu"] or env["vm"]["mem_total_bytes"] != PINNED["mem_total_bytes"]:
        p.append(f"VM size {env['vm']['ncpu']} CPUs / {env['vm']['mem_total_bytes']} B")
    if env["containers"]["other_running"] != 0:
        p.append(f"{env['containers']['other_running']} non-harness containers running (Kubernetes?)")
    # macOS automatic install stays on by the author's decision (10 Dec 2026): it is
    # recorded in every run.json (environment.macos_auto_install), not enforced.
    return p


def current_hashes(strict: bool, sched_path: Path) -> dict:
    paths = DATA_FILES + ["harness/batch.py", str(sched_path.resolve().relative_to(REPO))] \
        if sched_path.resolve().is_relative_to(REPO) else DATA_FILES + ["harness/batch.py"]
    proc = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain", "--", *paths],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        sys.exit("refusing to start: git status failed: " + proc.stderr.strip())
    status = proc.stdout.strip()
    if status and strict:
        sys.exit(f"refusing to start: uncommitted changes in data-producing files:\n{status}")
    if status:
        print(f"test batch, uncommitted data-producing files:\n{status}", flush=True)
    hashes = envinfo.code_hashes()
    return {f: hashes[f] for f in DATA_FILES}


def reference(out_dir: Path, env: dict, hashes: dict, strict: bool, sched_path: Path) -> dict:
    """The phase-wide reference: created by the first real batch, then enforced.
    The commit is recorded but not compared: commit 2 changes HEAD by design."""
    ref_path = out_dir / "reference.json"
    now = {"code": hashes, "host_build": host_build(env), "docker_desktop": env["docker_desktop"],
           "engine": env["docker"]["engine"],
           "runner": envinfo.code_hashes()["harness/batch.py"],
           "schedule": hashlib.sha256(sched_path.read_bytes()).hexdigest()[:16],
           "commit": subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"],
                                    capture_output=True, text=True).stdout.strip()}
    if not strict:
        return now
    if not ref_path.exists():
        ref_path.write_text(json.dumps(now, indent=1))
        return now
    ref = json.loads(ref_path.read_text())
    diffs = [k for k in ("code", "host_build", "docker_desktop", "engine", "runner", "schedule")
             if ref.get(k) != now[k]]
    if diffs:
        sys.exit(f"refusing to start: differs from this phase's reference ({ref_path}): {diffs}")
    return ref


def validate(rdir: Path, exit_code: int, batch: dict, ref: dict, strict: bool) -> tuple:
    """Health checks only. Returns (valid, reasons, role)."""
    reasons, role = [], None
    if exit_code != 0:
        reasons.append(f"run.py exited {exit_code}")
    run_json = rdir / "run.json"
    if not run_json.exists():
        return False, reasons + ["no run.json"], role
    r = json.loads(run_json.read_text())
    c = r.get("checks")
    if not c:
        return False, reasons + ["no checks in run.json"], role
    if r["failure_notes"]:
        reasons.append(f"{len(r['failure_notes'])} failure note(s)")
    rq = c["requests"]
    if rq["rows"] != rq["scheduled"]:
        reasons.append(f"request rows {rq['rows']} != scheduled {rq['scheduled']}")
    if not rq["send_lag_ms"]["p99"] <= 1.0:
        reasons.append("client send-lag p99 above 1 ms")
    if not rq["send_lag_ms"]["max"] <= MAX_SEND_LAG_MS:
        reasons.append(f"client stall: max send lag above {MAX_SEND_LAG_MS:.0f} ms")
    late = late_send_windows(rdir)
    if late:
        reasons.append(f"client stalls: {late} ten-second windows with >= {LATE_PER_WINDOW} sends "
                       f"over {LATE_SEND_MS:.0f} ms late")
    for m, x in c["missing_seconds"].items():
        bad = {k: v for k, v in x.items() if k != "ticks" and v}
        if bad:
            reasons.append(f"{m} missing {bad}")
    if c["snapshots_during_run"]:
        reasons.append("etcd snapshot during the run")
    if c["wall_minus_monotonic_s"] is None or abs(c["wall_minus_monotonic_s"]) > 1:
        reasons.append("wall and monotonic clocks disagree")
    if strict:  # the test batch only exercises the code path
        env = r["environment"]
        reasons += [f"environment at start: {x}" for x in environment_problems(env)]
        if host_build(env) != ref["host_build"]:
            reasons.append(f"host build changed: {host_build(env)}")
        after = envinfo.snapshot()
        reasons += [f"environment after: {x}" for x in environment_problems(after)]
        if host_build(after) != ref["host_build"]:
            reasons.append(f"host build changed during the run: {host_build(after)}")
    got = {f: r["environment"]["code_sha256"].get(f) for f in DATA_FILES}
    if got != ref["code"]:
        reasons.append("data-producing code differs from this phase's reference")
    if batch["fault"] != "none":
        ev = [json.loads(x) for x in (rdir / "events.jsonl").read_text().splitlines()]
        applied = r["fault"].get("applied") or {}
        if applied.get("failed_steps"):
            reasons.append(f"{applied['failed_steps']} failed fault step(s)")
        if applied.get("last_value") != batch["top"]:
            reasons.append(f"last fault value {applied.get('last_value')} != top {batch['top']}")
        if not any(e["kind"] == "fault_cleared" for e in ev):
            reasons.append("no fault_cleared event")
        fin = [e for e in ev if e["kind"] == "fault_final_stats"]
        if fin and "proxy" in fin[0]["readback"]:  # process backend: the proxy's own counters
            px = fin[0]["readback"]["proxy"]
            if px["queue_full"] or px["refused"]:
                reasons.append(f"delay proxy: {px['queue_full']} full queues, {px['refused']} refused connections")
        elif not fin or any(fin[0]["readback"][s]["dropped"] for s in ("member_side", "host_side")):
            reasons.append("netem drops, or no final netem statistics")
        role = r["fault"]["plan"].get("role_at_start")
    return not reasons, reasons, role


def late_send_windows(rdir: Path) -> int:
    """Number of 10 s windows (request labels k-9..k) holding >= LATE_PER_WINDOW sends
    more than LATE_SEND_MS late. Reads send times only, never latency."""
    import numpy as np
    import pandas as pd
    req = pd.read_parquet(rdir / "requests.parquet", columns=["t_s", "send_lag_ms"])
    req = req[req.t_s >= 0]
    labels = (np.floor(req["t_s"].to_numpy()).astype(int) + 1)
    late = (req["send_lag_ms"].to_numpy() > LATE_SEND_MS)
    per = np.bincount(labels, weights=late.astype(float))
    win = np.convolve(per, np.ones(10), mode="full")[: len(per)]
    return int((win >= LATE_PER_WINDOW).sum())


def wait_for_quiet(max_wait_s: int = 900) -> dict:
    """Scheduling only (no validity rule): before each run, wait until the machine
    is quiet (1-minute load < 3 and no single process above 40% CPU), at most
    max_wait_s. macOS runs maintenance jobs at night (Spotlight, malware scans,
    media analysis) that would otherwise stall the load client. On Linux, ps
    reports each process's CPU share over its whole lifetime, not its current
    share, so there the load average is the part of the test that reacts quickly."""
    t = time.time()
    while True:
        load1 = os.getloadavg()[0]
        out = subprocess.run(["ps", "-Ao", "pcpu=,comm="], capture_output=True, text=True).stdout
        top = max((float(l.split(None, 1)[0]), l.split(None, 1)[1].strip())
                  for l in out.splitlines() if l.strip() and "ps" != l.split()[-1].split("/")[-1])
        if load1 < 3.0 and top[0] < 40.0:
            return {"waited_s": round(time.time() - t), "load1": round(load1, 2), "quiet": True}
        if time.time() - t >= max_wait_s:
            return {"waited_s": round(time.time() - t), "load1": round(load1, 2), "quiet": False,
                    "busiest": f"{top[0]:.0f}% {top[1].split('/')[-1]}"}
        time.sleep(15)


def run_id_for(sched: dict, batch_name: str, slot: dict, attempt: int) -> str:
    base = f"p{sched['phase']}-{batch_name}-{slot['slot']}-s{slot['seed']}"
    return base + (f"-r{attempt}" if attempt else "")


def run_slot(sched: dict, batch_name: str, slot: dict, attempt: int) -> tuple:
    b, common = sched["batches"][batch_name], sched["common"]
    run_id = run_id_for(sched, batch_name, slot, attempt)
    cmd = [sys.executable, "-m", "harness.run", "--kind", b["kind"], "--fault", b["fault"],
           "--rate", str(common["rate"]), "--workers", str(common["workers"]),
           "--duration", str(b["duration"]), "--seed", str(slot["seed"]), "--split", common["split"],
           "--snapshot-count", str(common["snapshot_count"]), "--run-id", run_id]
    if "spin_ms" in common:  # absent in the Mac schedules, which keep the client's default
        cmd += ["--spin-ms", str(common["spin_ms"])]
    if b["fault"] != "none":
        cmd += ["--top", str(b["top"]), "--ramp-scale", str(b["ramp_scale"])]
    t = time.time()
    proc = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True)
    return run_id, proc.returncode, round(time.time() - t, 1), proc.stderr[-2000:]


def prior_state(log: Path, sched: dict, batch_name: str, slot: dict) -> tuple:
    """(done, attempts_used, invalid_count, orphans) for a slot, from the log and
    from run folders an interrupted batch left without a log record."""
    recs = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
    mine = [r for r in recs if r["slot"] == slot["slot"]]
    logged = {r["run_id"] for r in mine}
    orphans = [a for a in range(MAX_ATTEMPTS_PER_SLOT + 2)
               if (DATA_DIR / "runs" / run_id_for(sched, batch_name, slot, a)).exists()
               and run_id_for(sched, batch_name, slot, a) not in logged]
    done = any(r["valid"] for r in mine)
    attempts = len(mine) + len(orphans)
    invalid = sum(1 for r in mine if not r["valid"]) + len(orphans)
    return done, attempts, invalid, orphans


def main() -> None:
    sched_path, batch_name = Path(sys.argv[1]), sys.argv[2]
    sched = json.loads(sched_path.read_text())
    batch = sched["batches"][batch_name]
    strict = batch["kind"] != "test"
    env = envinfo.snapshot()
    problems = environment_problems(env)
    if problems and strict:
        sys.exit("refusing to start: " + "; ".join(problems))
    if problems:
        print("test batch, environment not yet as pinned: " + "; ".join(problems), flush=True)
    out_dir = DATA_DIR / sched_path.stem
    out_dir.mkdir(parents=True, exist_ok=True)
    ref = reference(out_dir, env, current_hashes(strict, sched_path), strict, sched_path)
    log = out_dir / f"batch-{batch_name}.jsonl"
    # Keep the Mac awake for the whole batch; a Linux server does not sleep.
    caff = subprocess.Popen(["caffeinate", "-i", "-s", "-w", str(os.getpid())]) if ON_MAC else None
    try:
        invalid_total = 0
        for slot in batch["slots"]:
            done, attempts, invalid, orphans = prior_state(log, sched, batch_name, slot)
            invalid_total += invalid
            for a in orphans:  # an interrupted run is an invalid attempt
                with log.open("a") as f:
                    f.write(json.dumps({"batch": batch_name, "slot": slot["slot"], "seed": slot["seed"],
                                        "run_id": run_id_for(sched, batch_name, slot, a), "attempt": a,
                                        "valid": False, "reasons": ["interrupted: no log record"],
                                        "finished": time.strftime("%Y-%m-%dT%H:%M:%S%z")}) + "\n")
            if done:
                print(f"{slot['slot']} already has a valid run; skipped", flush=True)
                continue
            while True:
                if attempts >= MAX_ATTEMPTS_PER_SLOT:
                    sys.exit(f"stopping: {attempts} invalid attempts in {slot['slot']}")
                if invalid_total >= MAX_INVALID_PER_BATCH:
                    sys.exit(f"stopping: {invalid_total} invalid runs in this batch")
                quiet = wait_for_quiet()
                run_id, code, wall_s, err = run_slot(sched, batch_name, slot, attempts)
                valid, reasons, role = validate(DATA_DIR / "runs" / run_id, code, batch, ref, strict)
                rec = {"batch": batch_name, "slot": slot["slot"], "seed": slot["seed"], "run_id": run_id,
                       "attempt": attempts, "valid": valid, "reasons": reasons, "wall_s": wall_s,
                       "role_at_start": role, "expected_role": slot.get("expected_role"),
                       "host_before_run": quiet, "finished": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
                if code != 0:
                    rec["stderr_tail"] = err
                with log.open("a") as f:
                    f.write(json.dumps(rec) + "\n")
                print(f"{slot['slot']} {run_id} {'VALID' if valid else 'INVALID'} "
                      f"{wall_s:.0f}s role={role} {'' if valid else reasons}", flush=True)
                attempts += 1
                if valid:
                    break
                invalid_total += 1
    finally:
        if caff:
            caff.terminate()
    print(f"batch {batch_name} complete", flush=True)


if __name__ == "__main__":
    main()
