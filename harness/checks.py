"""Phase 1 checks that are not ordinary runs.

  python -m harness.checks cpu    # 4.6: docker update --cpus on a running member
  python -m harness.checks rate   # 5.2-5.3: sustained write rate and client send lag

The rate check takes options, for a host unlike the Mac (all optional):
  python -m harness.checks rate --workers 1 --spin-ms 2 --steps 50,100,250,500 --tag small

Results are printed and saved under data/checks/.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import cluster, faults, procctl
from .config import BACKEND, DATA_DIR, cname
from .dockerctl import docker, docker_api_get

NS = 1_000_000_000


def _ncpu() -> float:
    if BACKEND == "process":
        return procctl.usable_cpus()
    return float(json.loads(docker("info", "--format", "{{json .NCPU}}").stdout))


def _client_load(tag: str, rate: float, duration: float, workers: int, start_in: float = 3.0,
                 spin_ms: float = 50.0):
    """Start client workers on a fresh run dir; returns (procs, cfg)."""
    rdir = DATA_DIR / "checks" / tag
    rdir.mkdir(parents=True, exist_ok=True)
    for old in rdir.glob("requests_w*.parquet"):  # never mix in files from an earlier probe
        old.unlink()
    cfg = {"run_dir": str(rdir), "t0_ns": time.monotonic_ns() + int(start_in * NS),
           "duration_s": duration, "rate": rate, "workers": workers, "keyspace": 10000,
           "value_bytes": 128, "request_timeout_s": 10.0, "spin_ms": spin_ms}
    (rdir / "config.json").write_text(json.dumps(cfg))
    procs = [subprocess.Popen([sys.executable, "-m", "harness.client", str(rdir / "config.json"), str(k)])
             for k in range(workers)]
    return procs, cfg, rdir


def _requests(rdir: Path, t0: int) -> pd.DataFrame:
    req = pd.concat([pd.read_parquet(p) for p in sorted(rdir.glob("requests_w*.parquet"))])
    req["t_s"] = (req["intended_ns"] - t0) / NS
    ok = req["status"] == 200
    req["latency_ms"] = np.where(ok, (req["done_ns"] - req["intended_ns"]) / 1e6, np.nan)
    req["send_lag_ms"] = np.where(req["sent_ns"] > 0, (req["sent_ns"] - req["intended_ns"]) / 1e6, np.nan)
    return req


def _cpu_sample(member: str) -> dict:
    s = docker_api_get(f"/containers/{cname(member)}/stats?stream=false&one-shot=true")["cpu_stats"]
    return {"t_ns": time.monotonic_ns(), "total_ns": s["cpu_usage"]["total_usage"],
            "periods": s["throttling_data"]["periods"],
            "throttled_periods": s["throttling_data"]["throttled_periods"]}


def check_cpu() -> dict:
    """Lower one member's CPU limit on a running cluster under load, read it back,
    watch throttling, then restore the baseline."""
    if BACKEND == "process":
        sys.exit("the CPU-limit check needs the Docker backend")
    baseline = _ncpu()
    cluster.start(token=f"mclp-cpucheck-{int(time.time())}", snapshot_count=100000,
                  baseline_cpus=baseline, helpers=False)
    member = "etcd1"
    procs, cfg, rdir = _client_load("cpu-check", rate=300, duration=24, workers=1)
    t0 = cfg["t0_ns"]
    try:
        return _cpu_windows(member, baseline, procs, rdir, t0)
    finally:
        cluster.teardown()


def _cpu_windows(member, baseline, procs, rdir, t0) -> dict:

    def at(s):
        while time.monotonic_ns() < t0 + int(s * NS):
            time.sleep(0.05)

    at(2); a = _cpu_sample(member)
    at(8); b = _cpu_sample(member)
    rb_low = faults.set_cpus(member, 0.1)
    at(9); c = _cpu_sample(member)
    at(16); d = _cpu_sample(member)
    rb_back = faults.set_cpus(member, baseline)
    at(17); e = _cpu_sample(member)
    at(23); f = _cpu_sample(member)
    for p in procs:
        p.wait(timeout=60)
    req = _requests(rdir, t0)

    def window(x, y):
        dt = (y["t_ns"] - x["t_ns"]) / NS
        dp = y["periods"] - x["periods"]
        return {"seconds": round(dt, 2), "cpu_cores": round((y["total_ns"] - x["total_ns"]) / (dt * NS), 3),
                "periods": dp, "throttled_periods": y["throttled_periods"] - x["throttled_periods"]}

    def lat(lo, hi):
        w = req[(req.t_s >= lo) & (req.t_s < hi) & (req.member == 0)]["latency_ms"]
        return {"p50": round(float(w.median()), 2), "p99": round(float(w.quantile(.99)), 2)}

    out = {"member": member, "baseline_cpus": baseline,
           "set_low": rb_low, "restore": rb_back,
           "baseline_window_2_8s": window(a, b), "limited_window_9_16s": window(c, d),
           "restored_window_17_23s": window(e, f),
           "member_latency_ms": {"2-8s": lat(2, 8), "9-16s": lat(9, 16), "17-23s": lat(17, 23)},
           "requests_ok": int((req.status == 200).sum()), "requests": int(len(req))}
    (rdir / "result.json").write_text(json.dumps(out, indent=1))
    return out


# Pinned before measuring (Phase 1 item 5.2): a step holds if
#  (a) every request returns 200 within the 10 s timeout,
#  (b) median latency over the hold's last 10 s <= 2 x the median over seconds 10-20,
#  (c) client send lag p99 <= 1 ms (otherwise the client, not etcd, is the limit).
STEPS = (250, 500, 1000, 2000, 4000, 8000)
HOLD_S = 40


def rate_step(rate: float, workers: int, spin_ms: float = 50.0, tag: str = "") -> dict:
    tag = f"rate-{tag + '-' if tag else ''}{int(rate)}"
    try:
        cluster.start(token=f"mclp-rate-{int(rate)}-{int(time.time())}", snapshot_count=1_000_000,
                      baseline_cpus=_ncpu(), helpers=False)
        procs, cfg, rdir = _client_load(tag, rate=rate, duration=HOLD_S, workers=workers, spin_ms=spin_ms)
        codes = [p.wait(timeout=HOLD_S + 60) for p in procs]
        req = _requests(rdir, cfg["t0_ns"])
    finally:
        cluster.teardown()
    complete = all(c == 0 for c in codes) and len(req) == round(rate * HOLD_S)
    ok = bool((req.status == 200).all()) and complete
    early = float(req[(req.t_s >= 10) & (req.t_s < 20)]["latency_ms"].median())
    late = float(req[req.t_s >= HOLD_S - 10]["latency_ms"].median())
    lag99 = float(req["send_lag_ms"].quantile(.99))
    done = req[req.status == 200]
    achieved = len(done) / HOLD_S
    res = {"rate": rate, "workers": workers, "spin_ms": spin_ms, "all_ok": ok,
           "status_counts": {str(k): int(v) for k, v in req.status.value_counts().items()},
           "achieved_per_s": round(achieved, 1),
           "median_ms_10_20s": round(early, 2), "median_ms_last10s": round(late, 2),
           "p99_ms": round(float(req["latency_ms"].quantile(.99)), 2),
           "send_lag_p99_ms": round(lag99, 3),
           "send_lag_max_ms": round(float(req["send_lag_ms"].max()), 3),
           "holds": ok and late <= 2 * early and lag99 <= 1.0,
           "client_limited": lag99 > 1.0}
    (rdir / "result.json").write_text(json.dumps(res, indent=1))
    return res


def check_rate(workers: int = 4, spin_ms: float = 50.0, steps: tuple = STEPS, tag: str = "") -> dict:
    results = []
    for r in steps:
        res = rate_step(r, workers, spin_ms, tag)
        results.append(res)
        print(json.dumps(res), flush=True)
        if not res["holds"]:
            break
    passing = [x for x in results if x["holds"]]
    if passing and not results[-1]["holds"] and not results[-1]["client_limited"]:
        mid = (passing[-1]["rate"] + results[-1]["rate"]) / 2
        res = rate_step(mid, workers, spin_ms, tag)
        results.append(res)
        print(json.dumps(res), flush=True)
        if res["holds"]:
            passing.append(res)
    sustained = max((x["rate"] for x in passing), default=None)
    run_rate = None
    if sustained and BACKEND == "docker":  # half the sustained rate (the Phase 1 rule)
        run_rate = max(100, int(sustained / 2 // 50 * 50))
    elif sustained:  # the same rule in finer steps, for hosts that sustain far less
        run_rate = max(25, int(sustained / 2 // 25 * 25))
    out = {"criterion": "see STEPS/holds in harness/checks.py", "hold_s": HOLD_S,
           "workers": workers, "spin_ms": spin_ms, "backend": BACKEND,
           "steps": results, "sustained_rate": sustained, "run_rate": run_rate,
           # True when the first failing step was limited by the client, not etcd.
           "sustained_is_lower_bound": bool(results and (results[-1]["holds"] or results[-1]["client_limited"]))}
    (DATA_DIR / "checks").mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "checks" / f"rate-probe{'-' + tag if tag else ''}.json").write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    from .run import acquire_lock
    _lock = acquire_lock()
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("cpu", "rate"))
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--spin-ms", type=float, default=50.0)
    ap.add_argument("--steps", default=",".join(map(str, STEPS)))
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    result = (check_cpu() if a.what == "cpu" else
              check_rate(a.workers, a.spin_ms, tuple(int(x) for x in a.steps.split(",")), a.tag))
    print(json.dumps(result, indent=1))
