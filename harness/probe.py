"""The Phase 1 checks for a new host on the process backend: is this machine good enough?

Usage: MCLP_BACKEND=process python -m harness.probe

In order:
  1. host facts: CPUs, memory, privileges, sleep precision, fsync time, CPU steal;
  2. delay calibration: the proxy's delay as seen from outside (Phase 1's netem test);
  3. the sustained-rate ladder (harness.checks), for client settings chosen by CPU
     count under a rule fixed before any measurement:
       8 or more CPUs: 4 workers with a 50 ms spin (the Mac's setting, unchanged);
       fewer:          1 worker with a 2 ms spin, 2 workers with a 2 ms spin, and
                       1 worker with a 50 ms spin (for a host that wakes sleepers late).
     The run rate is half the best sustained rate (the Phase 1 rule); on a tie the
     earlier setting wins;
  4. one fault-free run and one fault run (180 s each) at that rate, judged by the
     batch runner's own validity rules (P13).

These are test runs, never evidence, with seeds outside every registered set.
The summary reports health and timing only: for the fault run it gives no gap,
latency or lead value (P16, P17).
Everything lands in data/probe/, and data/probe.tar.gz holds all of it. The
archive is written even when a stage fails, with the error inside it.
"""
import http.client
import json
import os
import shutil
import statistics
import subprocess
import sys
import tarfile
import time
import traceback
from pathlib import Path

from . import batch, checks, cluster, envinfo, faults, procctl
from .config import BACKEND, DATA_DIR, HOST_PORT, MEMBERS, REPO
from .run import acquire_lock

OUT = DATA_DIR / "probe"
SMALL_STEPS = (50, 100, 250, 500, 1000, 2000, 4000)
RUN_S, TOP_MS = 180, 20
PLAN_MIN_RATE = 100  # docs/plan.md: at least 100 requests a second
SEEDS = {"faultfree": 9101, "fault": 9102}  # test seeds, as the test batch's 9001 and 9002


def say(msg: str) -> None:
    print(f"[probe {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def spread(xs: list) -> dict:
    xs = sorted(xs)
    return {"p50": round(xs[len(xs) // 2], 3), "p99": round(xs[min(len(xs) - 1, int(len(xs) * 0.99))], 3),
            "max": round(xs[-1], 3)}


def host_facts() -> dict:
    out = {"environment": envinfo.snapshot()}
    status = Path("/proc/self/status").read_text()
    out["cap_eff"] = next((l.split()[1] for l in status.splitlines() if l.startswith("CapEff")), None)
    out["uid"] = os.getuid()
    import resource
    out["nofile"] = resource.getrlimit(resource.RLIMIT_NOFILE)
    out["disk_free_gb"] = round(shutil.disk_usage(DATA_DIR).free / 1e9, 1)
    # How late a sleeping process is woken: it bounds the proxy's and the client's timing.
    sleeps = {}
    for ms in (1, 10):
        over = []
        for _ in range(300):
            t = time.monotonic_ns()
            time.sleep(ms / 1000)
            over.append((time.monotonic_ns() - t) / 1e6 - ms)
        sleeps[f"{ms}ms"] = spread(over)
    out["sleep_overshoot_ms"] = sleeps
    # fsync time on the disk the members will write to (etcd waits for it on every write).
    OUT.mkdir(parents=True, exist_ok=True)
    f, ts = OUT / "fsync.tmp", []
    with f.open("wb", buffering=0) as fh:
        for _ in range(200):
            fh.write(b"x" * 4096)
            t = time.monotonic_ns()
            os.fsync(fh.fileno())
            ts.append((time.monotonic_ns() - t) / 1e6)
    f.unlink()
    out["fsync_ms"] = spread(ts)
    a = procctl.host_cpu_ticks()
    time.sleep(5)
    b = procctl.host_cpu_ticks()
    total = sum(b.values()) - sum(a.values())
    out["idle_5s"] = {"busy_frac": round(1 - (b["idle"] - a["idle"] + b["iowait"] - a["iowait"]) / total, 4),
                      "steal_frac": round((b["steal"] - a["steal"]) / total, 4)}
    return out


def _rtt(port: int, n: int = 60) -> dict:
    """Round trip of GET /version on one kept-open connection (ms)."""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    xs = []
    for i in range(n + 5):
        t = time.monotonic_ns()
        c.request("GET", "/version")
        c.getresponse().read()
        if i >= 5:  # the first few include connecting
            xs.append((time.monotonic_ns() - t) / 1e6)
    c.close()
    return spread(xs)


def calibrate() -> dict:
    try:
        info = cluster.start(token=f"mclp-probe-{int(time.time())}", snapshot_count=1_000_000, baseline_cpus=0)
        leader = cluster.leader()
        member = next(m for m in MEMBERS if m != leader)
        other = next(m for m in MEMBERS if m not in (leader, member))
        levels, before = [], procctl.proxy_state()["late_counts"]
        for ms in (0, 1, 5, 10, 20):
            rb = faults.set_delay(member, None, ms)
            time.sleep(0.3)
            row = {"set_ms": ms, "readback_ms": rb["proxy"]["delay_ms"],
                   "delayed_member_rtt_ms": _rtt(HOST_PORT[member]),
                   "other_member_rtt_ms": _rtt(HOST_PORT[other])}
            now = procctl.proxy_state()["late_counts"]
            # How late the proxy's writers woke, by bucket; not the whole applied delay.
            row["proxy_wake_late_counts"] = [y - x for x, y in zip(before, now)]
            before = now
            levels.append(row)
        base = levels[0]["delayed_member_rtt_ms"]["p50"]
        for row in levels:  # a round trip crosses the delay twice
            row["added_rtt_ms"] = round(row["delayed_member_rtt_ms"]["p50"] - base, 3)
            row["expected_added_ms"] = 2 * row["set_ms"]
        faults.clear_delay(member, None)
        st = procctl.proxy_state()
        return {"start_seconds": info["seconds"], "leader": leader, "delayed_member": member,
                "levels": levels, "late_edges_us": st["late_edges_us"],
                "proxy": {k: st[k] for k in ("queue_full", "refused", "dial_failures", "accept_errors",
                                             "threads", "late_max_us")}}
    finally:
        cluster.teardown()


def one_run(run_id: str, fault: str, rate: int, workers: int, spin_ms: float, seed: int) -> dict:
    cmd = [sys.executable, "-m", "harness.run", "--kind", "test", "--fault", fault, "--rate", str(rate),
           "--workers", str(workers), "--duration", str(RUN_S), "--seed", str(seed),
           "--snapshot-count", "1000000", "--spin-ms", str(spin_ms), "--run-id", run_id]
    if fault != "none":
        cmd += ["--top", str(TOP_MS)]
    t = time.time()
    proc = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True)
    rdir = DATA_DIR / "runs" / run_id
    hashes = envinfo.code_hashes()
    ref = {"code": {f: hashes[f] for f in batch.DATA_FILES}}
    valid, reasons, role = batch.validate(rdir, proc.returncode, {"fault": fault, "top": TOP_MS}, ref, False)
    out = {"run_id": run_id, "fault": fault, "exit_code": proc.returncode, "wall_s": round(time.time() - t, 1),
           "valid": valid, "reasons": reasons, "role_at_start": role,
           "late_send_windows": batch.late_send_windows(rdir) if (rdir / "requests.parquet").exists() else None}
    if proc.returncode != 0:
        out["stderr_tail"] = proc.stderr[-1500:]
    try:
        r = json.loads((rdir / "run.json").read_text())
        c = r["checks"]
        out["send_lag_ms"] = c["requests"]["send_lag_ms"]
        out["requests"] = {k: c["requests"][k] for k in ("scheduled", "rows", "ok")}
        out["read_skew_ms"] = c["read_skew_ms"]
        out["wall_minus_monotonic_s"] = c["wall_minus_monotonic_s"]
        import pandas as pd
        mem = pd.read_parquet(rdir / "members.parquet")
        run = mem[(mem.tick >= 1) & (mem.tick <= RUN_S)]
        out["host_busy_cpus"] = spread(run["host_busy_cpus"].dropna().tolist())
        out["host_steal_cpus"] = spread(run["host_steal_cpus"].dropna().tolist())
        out["member_cpu_cores"] = {m: round(float(d["cpu_cores"].mean()), 3) for m, d in run.groupby("member")}
        out["proxy_cpu_cores"] = spread(run[run.member == MEMBERS[0]]["proxy_cpu_cores"].dropna().tolist())
        fsync = run.groupby("member")[["wal_fsync_duration_seconds_sum", "wal_fsync_duration_seconds_count"]]
        d = fsync.last() - fsync.first()
        out["wal_fsync_mean_ms"] = {m: round(1000 * float(x.iloc[0] / x.iloc[1]), 3) if x.iloc[1] else None
                                    for m, x in d.iterrows()}
        if fault == "none":  # fault-free only: the latency this machine gives at this rate
            out["latency_ms"] = c["requests"]["latency_ms_ok_only"]
        else:  # the fault itself, never its effect
            out["fault_applied"] = r["fault"].get("applied")
            ev = [json.loads(x) for x in (rdir / "events.jsonl").read_text().splitlines()]
            fin = [e for e in ev if e["kind"] == "fault_final_stats"]
            if fin:
                px = fin[0]["readback"]["proxy"]
                out["proxy_final"] = {k: px[k] for k in ("queue_full", "refused", "dial_failures", "accept_errors",
                                                         "threads", "late_max_us", "late_edges_us", "late_counts")}
            # The instrument's own check, from the once-a-second round trip through each
            # member's front port: the delayed member's should rise by twice the delay,
            # and the other members' should not move while the fault is on.
            member = r["fault"]["plan"]["member"]
            start = int(r["fault"]["plan"]["start_s"])
            rtt = lambda sel, lo, hi: round(float(mem[sel & (mem.tick > lo) & (mem.tick <= hi)]  # noqa: E731
                                                  ["ping_rtt_ms"].median()), 2)
            out["probe_rtt_ms"] = {
                "delayed_member_before_fault": rtt(mem.member == member, 5, start),
                "delayed_member_at_top": rtt(mem.member == member, RUN_S - 5, RUN_S),
                "expected_rise_at_top": 2 * TOP_MS,
                "other_members_before_fault": rtt(mem.member != member, 5, start),
                "other_members_at_top": rtt(mem.member != member, RUN_S - 5, RUN_S)}
    except Exception as e:  # noqa: BLE001 - the verdict above already says the run failed
        out["summary_error"] = repr(e)[:300]
    return out


def stages(result: dict, save, stamp: str) -> None:
    lock = acquire_lock()
    try:
        say("1/4 host facts")
        result["host"] = host_facts()
        save()
        ncpu = result["host"]["environment"]["vm"]["ncpu"]
        say(f"    {ncpu} CPUs, {result['host']['environment']['linux']['chip']}")
        say("2/4 delay calibration")
        result["calibration"] = calibrate()
        save()
        for row in result["calibration"]["levels"]:
            say(f"    set {row['set_ms']:>2} ms: round trip +{row['added_rtt_ms']} ms (expected +{row['expected_added_ms']})")
        settings = ([(4, 50.0, checks.STEPS)] if ncpu >= 8 else
                    [(1, 2.0, SMALL_STEPS), (2, 2.0, SMALL_STEPS), (1, 50.0, SMALL_STEPS)])
        result["rate"] = []
        for workers, spin_ms, steps in settings:
            say(f"3/4 rate ladder: {workers} worker(s), {spin_ms:g} ms spin (about 45 s a step)")
            r = checks.check_rate(workers, spin_ms, steps, tag=f"w{workers}s{int(spin_ms)}")
            result["rate"].append(r)
            save()
            say(f"    sustained {r['sustained_rate']} req/s -> run rate {r['run_rate']}")
    finally:
        lock.close()  # the two runs below take the lock themselves

    best = max(result["rate"], key=lambda r: r["sustained_rate"] or 0)
    if not best["sustained_rate"]:
        result["verdict"] = "no rate held on this machine"
        say(result["verdict"])
        return
    rate, workers, spin_ms = best["run_rate"], best["workers"], best["spin_ms"]
    result["chosen"] = {"rate": rate, "workers": workers, "spin_ms": spin_ms,
                        "sustained_rate": best["sustained_rate"]}
    if rate < PLAN_MIN_RATE:
        result["verdict"] = (f"run rate {rate} req/s is below the plan's minimum of {PLAN_MIN_RATE}: "
                             "this machine does not fit the plan as it stands")
        say(result["verdict"])
    result["runs"] = []
    for label, fault in (("faultfree", "none"), ("fault", "netem")):
        say(f"4/4 {label} run, {RUN_S} s at {rate} req/s")
        r = one_run(f"probe-{stamp}-{label}", fault, rate, workers, spin_ms, SEEDS[label])
        result["runs"].append(r)
        save()
        say(f"    {'VALID' if r['valid'] else 'INVALID'} {r['reasons'] or ''}")


def main() -> None:
    if BACKEND != "process":
        sys.exit("the probe is for the process backend: set MCLP_BACKEND=process")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    OUT.mkdir(parents=True, exist_ok=True)
    result = {"started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "stamp": stamp}

    def save() -> None:
        (OUT / "probe.json").write_text(json.dumps(result, indent=1, default=str))

    failed = False
    try:
        stages(result, save, stamp)
    except BaseException:  # noqa: BLE001 - recorded, bundled, then reported by the exit code
        failed = True
        result["error"] = traceback.format_exc()
        say("FAILED:\n" + result["error"])
    result["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    save()

    bundle = DATA_DIR / "probe.tar.gz"
    with tarfile.open(bundle, "w:gz") as t:
        t.add(OUT, arcname="probe")
        if (DATA_DIR / "checks").exists():
            t.add(DATA_DIR / "checks", arcname="checks")
        if procctl.LOG_DIR.exists():  # only after a failure: the logs of a cluster still up
            t.add(procctl.LOG_DIR, arcname="live-logs")
        for r in result.get("runs", []):
            rdir = DATA_DIR / "runs" / r["run_id"]
            if rdir.exists():
                t.add(rdir, arcname=f"runs/{r['run_id']}")
    try:
        cluster.teardown()  # nothing is left running, whatever happened above
    except Exception:  # noqa: BLE001
        pass
    say(f"done: {bundle} ({bundle.stat().st_size / 1e6:.1f} MB)")
    # A compact copy for the screen, in case the file cannot be fetched.
    short = {k: result.get(k) for k in ("stamp", "error", "verdict", "chosen", "calibration", "runs")}
    host = result.get("host") or {}
    short["host"] = {k: v for k, v in host.items() if k != "environment"}
    env = host.get("environment")
    if env:
        short["machine"] = {"cpus": env["vm"]["ncpu"], "chip": env["linux"]["chip"], "kernel": env["linux"]["kernel"],
                            "mem_bytes": env["vm"]["mem_total_bytes"],
                            "virtualization": env["linux"]["virtualization"],
                            "notebook": env["host"]["notebook"], "gpu": env["host"]["gpu"]}
    short["rate"] = [{"workers": r["workers"], "spin_ms": r["spin_ms"], "sustained": r["sustained_rate"],
                      "run_rate": r["run_rate"],
                      "steps": [{k: s[k] for k in ("rate", "holds", "client_limited", "median_ms_10_20s",
                                                   "p99_ms", "send_lag_p99_ms", "send_lag_max_ms")}
                                for s in r["steps"]]} for r in result.get("rate", [])]
    print("=====PROBE SUMMARY BEGIN=====")
    print(json.dumps(short, indent=1, default=str))
    print("=====PROBE SUMMARY END=====", flush=True)
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
