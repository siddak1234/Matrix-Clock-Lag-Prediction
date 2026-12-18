"""One run: fresh cluster, open-loop load, per-second collection, optional fault,
records, teardown (plan step 1: 'one script per run').

Usage:
  .venv/bin/python -m harness.run --kind smoke --fault netem --top 20 \
      --rate 2000 --workers 4 --seed 1 --snapshot-count 1000000

Fault design (plan, 'The fault'): one member chosen at random slows down
gradually; the fault starts at a random time 30-60 s into the run and ramps
over 60-120 s to its top severity, then holds until the run ends.

Outputs in data/runs/<run_id>/:
  run.json                 config, fault plan and steps, environment, checks
  requests.parquet         one row per request (latency_ms is NaN unless status 200)
  members.parquet          one row per member per tick (gap, warnings, CPU, ping)
  latency_seconds.parquet  per-second latency, overall and per member
  events.jsonl             cluster, fault and cleanup events with Mac-clock times
  logs/<member>.log        each member's full log
Time convention: tick k is the instant t0 + k s. Per-second counts are labelled
by the end of their window: requests by intended send time in [k-1, k)
(label floor(t_s) + 1); log lines, pings and CPU-stat differences in (k-1, k].
"""
import argparse
import fcntl
import json
import os
import random
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

from . import cluster, envinfo, faults, procctl
from .collector import LOG_CLASSES
from .config import (BACKEND, DATA_DIR, ETCD_DEFAULTS, ETCD_IMAGE, FORWARD_PORT, HOST_PORT, MEMBERS,
                     ON_MAC, PEER_PORT, REAL_CLIENT_PORT, cname)
from .dockerctl import docker

NS = 1_000_000_000


def acquire_lock():
    """Only one harness job at a time: every job uses the same container names and ports."""
    DATA_DIR.mkdir(exist_ok=True)
    f = open(DATA_DIR / ".harness.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("another harness job is running (data/.harness.lock is held)")
    return f


def sleep_until(t_ns: int) -> None:
    while True:
        wait = t_ns - time.monotonic_ns()
        if wait <= 0:
            return
        time.sleep(min(wait / NS, 0.25))


class Events:
    def __init__(self, path: Path):
        self.f = path.open("a")

    def __call__(self, kind: str, **kw) -> None:
        kw.update(kind=kind, t_ns=time.monotonic_ns(), wall=time.time())
        self.f.write(json.dumps(kw, default=str) + "\n")
        self.f.flush()


def plan_fault(rng: random.Random, ramp_scale: float = 1.0) -> dict:
    """Draw order is fixed (member, start, ramp), so a seed keeps its member and
    start at any ramp_scale and its ramp scales with it (to within 1 ms of rounding).
    ramp_scale 2 is the plan's single permitted slowdown (Phase 2 pin)."""
    return {"member": rng.choice(MEMBERS), "start_s": round(rng.uniform(30, 60), 3),
            "ramp_s": round(rng.uniform(60 * ramp_scale, 120 * ramp_scale), 3),
            "ramp_scale": ramp_scale}


def severity(args, frac: float):
    """Netem: linear ramp in whole ms. CPU: geometric ramp from cpu_start to top,
    so the limit keeps tightening at the same relative rate (a linear ramp from the
    VM's 8 CPUs would only bite in the last few percent of the ramp)."""
    if args.fault == "netem":
        return int(round(args.top * frac))
    return round(args.cpu_start * (args.top / args.cpu_start) ** frac, 2)


def readback_matches(fault: str, value, rb: dict) -> bool:
    if fault == "netem" and BACKEND == "process":
        px = rb["proxy"]  # the faulted member at the value, every other member at zero
        return px["delay_ms"] == value and not any(px["other_members_ms"].values())
    if fault == "netem":
        return all(rb[side]["delay"] == f"{value}ms" for side in ("member_side", "host_side"))
    return rb["readback_nanocpus"] == round(value * 1e9)


def inject(args, cfg, plan: dict, veth: str | None, ev: Events) -> dict:
    """Step the fault once a second until the run ends. A failed step is logged and
    retried the next second, so one docker hiccup does not lose the run."""
    t0, t_end = cfg["t0_ns"], cfg["t0_ns"] + int(cfg["duration_s"] * NS)
    t_fault = t0 + int(plan["start_s"] * NS)
    sleep_until(t_fault)
    leader = cluster.leader()
    plan["leader_at_start"] = leader
    plan["role_at_start"] = ("unknown" if leader is None
                             else "leader" if leader == plan["member"] else "follower")
    ev("fault_start", **plan)
    last = 0 if args.fault == "netem" else args.cpu_start
    first_step_s, failures, k = None, 0, 0
    while True:
        t_step = t_fault + k * NS
        if t_step >= t_end:
            break
        sleep_until(t_step)
        value = severity(args, min(1.0, (t_step - t_fault) / (plan["ramp_s"] * NS)))
        due = value > last if args.fault == "netem" else value < last
        if due:
            t_before = time.monotonic_ns()
            try:
                rb = (faults.set_delay(plan["member"], veth, value) if args.fault == "netem"
                      else faults.set_cpus(plan["member"], value))
                if not readback_matches(args.fault, value, rb):
                    raise RuntimeError(f"read-back does not match {value}: {rb}")
                ev("fault_step", value=value,
                   unit="ms one-way, each side" if args.fault == "netem" else "cpus",
                   t_before_ns=t_before, t_after_ns=time.monotonic_ns(), readback=rb)
                last = value
                if first_step_s is None:
                    first_step_s = round((time.monotonic_ns() - t0) / NS, 3)
            except Exception as e:  # noqa: BLE001 - logged, retried next second
                failures += 1
                ev("fault_step_failed", value=value, error=repr(e)[:300])
        k += 1
    ev("fault_hold_end", last_value=last)
    return {"last_value": last, "first_step_s": first_step_s, "failed_steps": failures}


def clear_fault(args, plan: dict, veth: str | None, baseline_cpus: float, ev: Events) -> None:
    if args.fault == "netem" and (veth or BACKEND == "process"):
        try:
            ev("fault_final_stats", readback=faults.show(plan["member"], veth))
        except Exception as e:  # noqa: BLE001
            ev("fault_final_stats_failed", error=repr(e)[:300])
        ev("fault_cleared", readback=faults.clear_delay(plan["member"], veth))
    elif args.fault == "cpu":
        ev("fault_cleared", readback=faults.set_cpus(plan["member"], baseline_cpus))


def proxy_snapshot(ev: Events, when: str) -> None:
    """Process backend: record the delay proxy's own counters (they count from the
    proxy's start, so the difference between two records covers the time between)."""
    if BACKEND != "process":
        return
    try:
        ev("proxy_state", when=when, state=procctl.proxy_state())
    except Exception as e:  # noqa: BLE001 - a record only; the run's checks do not depend on it
        ev("proxy_state_failed", when=when, error=repr(e)[:300])


def save_logs(rdir: Path, notes: list) -> None:
    (rdir / "logs").mkdir(exist_ok=True)
    if BACKEND == "process":  # the members and the proxy wrote their logs to files
        for name in (*MEMBERS, procctl.PROXY):
            try:
                (rdir / "logs" / f"{name}.log").write_bytes(procctl.log_path(name).read_bytes())
            except OSError as e:
                notes.append(f"log of {name} not saved: {e!r}")
        return
    for m in MEMBERS:
        try:
            r = docker("logs", "--timestamps", cname(m), check=False, timeout=60)
            (rdir / "logs" / f"{m}.log").write_text(r.stdout + r.stderr)
            if r.returncode != 0:
                notes.append(f"docker logs {m} exited {r.returncode}")
        except subprocess.TimeoutExpired:
            notes.append(f"docker logs {m} timed out")


def finalize(rdir: Path, cfg: dict, notes: list) -> dict:
    """Turn raw samples into the run's tables and checks."""
    t0, dur = cfg["t0_ns"], cfg["duration_s"]

    # Requests.
    parts = sorted(rdir.glob("requests_w*.parquet"))
    if len(parts) != cfg["workers"]:
        notes.append(f"{len(parts)} of {cfg['workers']} client worker files present")
    req = pd.concat([pd.read_parquet(p) for p in parts], ignore_index=True).sort_values("i")
    req["member"] = req["member"].map(dict(enumerate(MEMBERS)))
    req["t_s"] = (req["intended_ns"] - t0) / NS
    ok = req["status"] == 200
    req["latency_ms"] = np.where(ok, (req["done_ns"] - req["intended_ns"]) / 1e6, np.nan)
    req["send_lag_ms"] = np.where(req["sent_ns"] > 0, (req["sent_ns"] - req["intended_ns"]) / 1e6, np.nan)
    req.to_parquet(rdir / "requests.parquet", index=False)
    for p in parts:
        p.unlink()

    # Per-second latency, labelled by window end; a failed or unsent request counts
    # as slower than any target (latency +inf) so failures never lower the tail.
    req["second"] = np.floor(req["t_s"]).astype(int) + 1
    req["lat_eff"] = req["latency_ms"].where(ok, np.inf)
    frames = []
    for name, grp in [("all", req)] + [(m, req[req.member == m]) for m in MEMBERS]:
        g = grp.groupby("second")
        frames.append(pd.DataFrame({"member": name, "requests": g.size(),
                                    "failed": (grp["status"] != 200).groupby(grp["second"]).sum(),
                                    "p50_ms": g["lat_eff"].quantile(0.5),
                                    "p99_ms": g["lat_eff"].quantile(0.99),
                                    "p999_ms": g["lat_eff"].quantile(0.999),
                                    "max_ms": g["lat_eff"].max()}).reset_index())
    pd.concat(frames).to_parquet(rdir / "latency_seconds.parquet", index=False)

    # Members.
    raw = pd.read_parquet(rdir / "collector_raw.parquet")
    raw = raw.rename(columns={"proposals_committed_total": "committed",
                              "proposals_applied_total": "applied"})
    for c in ("committed", "applied"):
        if c not in raw:
            raw[c] = np.nan
        raw.loc[raw[c] <= 0, c] = np.nan  # 0 right after start = not set yet
    # A member's committed gauge is set after its WAL save and can trail its own
    # applied gauge for an instant, so its known commit is max(committed, applied).
    known = raw[["committed", "applied"]].max(axis=1, skipna=False)
    raw["n_read"] = known.groupby(raw["tick"]).transform("count")
    raw["committed_max"] = known.groupby(raw["tick"]).transform("max").where(raw["n_read"] == len(MEMBERS))
    raw["gap"] = raw["committed_max"] - raw["applied"]
    raw["apply_backlog"] = known - raw["applied"]
    raw["read_ns"] = (raw["metrics_req_ns"] + raw["metrics_arr_ns"]) // 2
    raw["read_skew_ms"] = (raw.groupby("tick")["read_ns"].transform("max")
                           - raw.groupby("tick")["read_ns"].transform("min")) / 1e6
    raw = raw.sort_values(["member", "tick"]).reset_index(drop=True)
    if "stats_read" in raw:
        ts = pd.to_datetime(raw["stats_read"], utc=True, format="ISO8601")
        raw["stats_read_ns"] = ts.astype("int64").astype("Int64").mask(ts.isna())
        g = raw.groupby("member")
        d_read = g["stats_read_ns"].diff().astype("float64")
        d_per = g["cpu_periods"].diff()
        raw["cpu_cores"] = g["cpu_total_ns"].diff() / d_read
        raw["throttle_frac"] = (g["cpu_throttled_periods"].diff() / d_per).where(d_per > 0)
        raw["throttled_ms"] = g["cpu_throttled_ns"].diff() / 1e6
    elif "stats_read_ns" in raw:  # process backend: CPU time from /proc, no CPU limit
        g = raw.groupby("member")
        d_read = g["stats_read_ns"].diff().astype("float64")
        raw["cpu_cores"] = g["cpu_total_ns"].diff() / d_read
        raw["throttle_frac"], raw["throttled_ms"] = np.nan, np.nan
        # Host counters are in clock ticks (100 a second): CPUs busy, and CPUs' worth
        # of time the host gave to other machines, over the second before each tick.
        tick_s = d_read / NS * os.sysconf("SC_CLK_TCK")
        raw["host_busy_cpus"] = g["host_busy_ticks"].diff() / tick_s
        raw["host_steal_cpus"] = g["host_steal_ticks"].diff() / tick_s
        raw["proxy_cpu_cores"] = g["proxy_cpu_total_ns"].diff() / d_read

    followers = json.loads((rdir / "followers.json").read_text())
    early_end = {(e["stream"], e["member"]): e["end_ns"] for e in followers["ends"]
                 if e["end_ns"] < followers["stopped_ns"]}
    logs = pd.read_parquet(rdir / "log_events.parquet")
    for c in LOG_CLASSES:
        raw[f"log_{c}"] = 0
    if len(logs):
        logs["tick"] = np.ceil((logs["t_ns"] - t0) / NS).astype(int)
        counts = logs.groupby(["tick", "member", "class"]).size().unstack(fill_value=0)
        for c in counts.columns:
            col = f"log_{c}"
            ser = counts[c].rename(col)
            raw = raw.drop(columns=[col], errors="ignore").merge(
                ser.reset_index(), on=["tick", "member"], how="left")
            raw[col] = raw[col].fillna(0).astype(int)
    for (stream, m), end_ns in early_end.items():
        if stream == "logs":  # follower died: its counts after that point are unknown
            sel = (raw.member == m) & (raw.t_sched_ns > end_ns)
            raw.loc[sel, [f"log_{c}" for c in LOG_CLASSES]] = np.nan
            notes.append(f"log follower for {m} ended early")
        else:
            notes.append(f"ping follower for {m} ended early")

    # Ping: the latest reply in the 1.5 s before each tick (BusyBox's interval is
    # ~1.001 s, so binning by arrival would leave occasional empty seconds).
    pings = pd.read_parquet(rdir / "ping.parquet")
    raw["ping_rtt_ms"], raw["ping_age_ms"] = np.nan, np.nan
    if len(pings):
        parts_m = []
        for m in MEMBERS:
            left = raw[raw.member == m].sort_values("t_sched_ns")
            right = pings[pings.member == m].sort_values("t_ns")[["t_ns", "rtt_ms"]]
            j = pd.merge_asof(left.drop(columns=["ping_rtt_ms", "ping_age_ms"]), right,
                              left_on="t_sched_ns", right_on="t_ns", direction="backward",
                              tolerance=int(1.5 * NS))
            j["ping_rtt_ms"] = j.pop("rtt_ms")
            j["ping_age_ms"] = (j["t_sched_ns"] - j.pop("t_ns")) / 1e6
            parts_m.append(j)
        raw = pd.concat(parts_m, ignore_index=True)
    raw.to_parquet(rdir / "members.parquet", index=False)

    # Checks.
    in_run = raw[(raw["tick"] >= 0) & (raw["tick"] <= int(dur))]
    late = (in_run["metrics_req_ns"] - in_run["t_sched_ns"]) > NS // 2
    missing = {}
    for m, d in in_run.groupby("member"):
        missing[m] = {"ticks": int(len(d)), "metrics": int(d["metrics_error"].notna().sum()),
                      "stats": int(d["stats_error"].notna().sum()) if "stats_error" in d else None,
                      "gap": int(d["gap"].isna().sum()), "ping": int(d["ping_rtt_ms"].isna().sum()),
                      "late_ticks": int(late[d.index].sum()),
                      "log_counts_unknown": int(d["log_slow_apply"].isna().sum())}
    snapshots = int((logs["class"] == "snapshot").sum()) if len(logs) else 0
    if snapshots:
        notes.append(f"{snapshots} etcd snapshot(s) during the run (D9 says none)")
    ev = [json.loads(x) for x in (rdir / "events.jsonl").read_text().splitlines()]
    st = next((e for e in ev if e["kind"] == "load_started"), None)
    fin = next((e for e in ev if e["kind"] == "load_finished"), None)
    sleep_gap_s = None
    if st and fin:  # the Mac's monotonic clock stops while asleep; wall time does not
        sleep_gap_s = round((fin["wall"] - st["wall"]) - (fin["t_ns"] - st["t_ns"]) / NS, 3)
        if abs(sleep_gap_s) > 1:
            why = "the Mac may have slept" if ON_MAC else "the host was paused or its wall clock was stepped"
            notes.append(f"wall and monotonic clocks disagree by {sleep_gap_s} s: {why}")
    scheduled = int(round(cfg["rate"] * cfg["duration_s"]))
    q = lambda s, p: float(s.quantile(p))  # noqa: E731
    lat_ok = req.loc[ok, "latency_ms"]
    return {
        "requests": {"scheduled": scheduled, "rows": int(len(req)), "ok": int(ok.sum()),
                     "status_counts": {str(k): int(v) for k, v in req["status"].value_counts().items()},
                     "latency_ms_ok_only": {"p50": q(lat_ok, .5), "p99": q(lat_ok, .99),
                                            "p999": q(lat_ok, .999), "max": float(lat_ok.max())},
                     "send_lag_ms": {"p50": q(req["send_lag_ms"], .5), "p99": q(req["send_lag_ms"], .99),
                                     "max": float(req["send_lag_ms"].max())}},
        "missing_seconds": missing,
        "read_skew_ms": {"p50": q(in_run["read_skew_ms"], .5), "max": float(in_run["read_skew_ms"].max())},
        "snapshots_during_run": snapshots,
        "wall_minus_monotonic_s": sleep_gap_s,
        "tables": {"requests": int(len(req)), "members": int(len(raw)), "log_events": int(len(logs)),
                   "ping": int(len(pings))},
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", required=True, help="test, smoke, faultfree, fault")
    ap.add_argument("--fault", choices=("none", "netem", "cpu"), default="none")
    ap.add_argument("--top", type=float, default=0, help="netem: one-way ms per side; cpu: lowest cpus")
    ap.add_argument("--cpu-start", type=float, default=None, help="cpu fault: limit at ramp start")
    ap.add_argument("--rate", type=float, required=True, help="requests per second")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--duration", type=float, default=180)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--split", default="none", help="train, val, test or none")
    ap.add_argument("--ramp-scale", type=float, default=1.0,
                    help="ramp length multiplier; 2 = the plan's one permitted slowdown")
    ap.add_argument("--snapshot-count", type=int, required=True)
    ap.add_argument("--keyspace", type=int, default=10000)
    ap.add_argument("--value-bytes", type=int, default=128)
    ap.add_argument("--timeout", type=float, default=10.0, help="per-request timeout, s")
    ap.add_argument("--allow-battery", action="store_true", help="allow non-test runs on battery")
    ap.add_argument("--spin-ms", type=float, default=50.0,
                    help="how long before each send the client stops sleeping and keeps yielding")
    ap.add_argument("--run-id", default=None)
    args = ap.parse_args()
    if args.fault == "netem" and args.top < 1:
        ap.error("--top must be at least 1 ms for netem")
    if args.fault == "cpu" and BACKEND == "process":
        ap.error("the CPU-limit fault needs the Docker backend")
    if args.snapshot_count <= args.rate * (args.duration + 20):
        ap.error("--snapshot-count must exceed rate x (duration + 20 s): D9 allows no snapshot in a run")
    if args.fault != "none" and args.duration < 60 + 120 * args.ramp_scale:
        ap.error("fault runs need --duration >= 60 + 120 x ramp-scale s (latest start + longest ramp)")

    lock = acquire_lock()  # noqa: F841 - held for the process lifetime
    signal.signal(signal.SIGTERM, signal.default_int_handler)  # SIGTERM runs the cleanup below
    # Keep the Mac awake for the run; a Linux server does not sleep.
    caff = subprocess.Popen(["caffeinate", "-i", "-s", "-w", str(os.getpid())]) if ON_MAC else None
    run_id = args.run_id or f"{time.strftime('%Y%m%d-%H%M%S')}-{args.kind}-s{args.seed}"
    rdir = DATA_DIR / "runs" / run_id
    rdir.mkdir(parents=True, exist_ok=False)
    ev = Events(rdir / "events.jsonl")
    plan = plan_fault(random.Random(args.seed), args.ramp_scale) if args.fault != "none" else None
    notes: list = []
    record = {"run_id": run_id, "kind": args.kind, "seed": args.seed, "split": args.split,
              "created_wall": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "args": vars(args),
              "failure_notes": notes, "time_convention": __doc__.split("Time convention:")[1].strip()}
    veth, fault_applied, procs = None, False, []
    baseline_cpus = 8.0
    try:
        record["environment"] = envinfo.snapshot()
        if ON_MAC:  # power rules apply to the laptop only
            pw = record["environment"]["mac"]["power"]
            if pw["source"] != "AC" or pw["low_power_mode"]:
                if args.kind in ("test", "smoke") or args.allow_battery:
                    notes.append(f"power: {pw['source']}, low power mode {pw['low_power_mode']}")
                else:
                    raise SystemExit(f"{args.kind} runs need AC power and Low Power Mode off ({pw})")
        baseline_cpus = float(record["environment"]["vm"]["ncpu"])
        if args.fault == "cpu":
            args.cpu_start = args.cpu_start or baseline_cpus
            if not 0.01 <= args.top < args.cpu_start <= baseline_cpus:
                raise SystemExit("cpu fault needs 0.01 <= --top < --cpu-start <= VM CPUs")
        ev("cluster_starting")
        cinfo = cluster.start(token=f"mclp-{run_id}", snapshot_count=args.snapshot_count,
                              baseline_cpus=baseline_cpus)
        ev("cluster_ready", leader=cluster.leader(), **cinfo["seconds"])
        if args.fault == "netem":
            veth = faults.host_veth(plan["member"])
        pre_s = 5
        # t0 leaves room for the collector's pre-run ticks and process start-up.
        cfg = {"run_dir": str(rdir), "t0_ns": time.monotonic_ns() + (pre_s + 5) * NS,
               "duration_s": args.duration, "pre_s": pre_s, "post_s": 5, "rate": args.rate,
               "workers": args.workers, "keyspace": args.keyspace, "value_bytes": args.value_bytes,
               "request_timeout_s": args.timeout, "spin_ms": args.spin_ms}
        (rdir / "config.json").write_text(json.dumps(cfg, indent=1))
        record.update(
            config=cfg,
            load={"rate": args.rate, "workers": args.workers, "mix": "writes only (D5)",
                  "request": "POST /v3/kv/put via the JSON gateway", "keyspace": args.keyspace,
                  "value_bytes": args.value_bytes, "spread": "request i -> member i mod 3",
                  "timeout_s": args.timeout,
                  "client_location": "Mac (D3)" if ON_MAC else "the Linux host that runs the cluster (D3)"},
            cluster={"backend": BACKEND,
                     "image": ETCD_IMAGE if BACKEND == "docker" else None,
                     "binaries": procctl.versions() if BACKEND == "process" else None,
                     "peer_links": "plain HTTP" if BACKEND == "docker" else "plain HTTP, through the delay proxy",
                     **({"ports": {"client_front": HOST_PORT, "client_real": REAL_CLIENT_PORT,
                                   "peer": PEER_PORT, "proxy_forward": FORWARD_PORT},
                         "member_proxy_setting": "HTTP_PROXY=socks5://127.0.0.1:<the member's forward port>",
                         "ping_method": "HTTP GET /version through the front port, 0.5 s before each tick"}
                        if BACKEND == "process" else {}),
                     "members": list(MEMBERS), "snapshot_count": args.snapshot_count,
                     "defaults_kept": ETCD_DEFAULTS, **cinfo},
            fault={"type": args.fault, "plan": plan, "top": args.top, "cpu_start": args.cpu_start,
                   "mechanism": (None if args.fault != "netem" else
                                 "netem on both ends of the member's link" if BACKEND == "docker"
                                 else "delay proxy (proxy/delayproxy.go)"),
                   "scope": "all traffic, both directions (D6)" if args.fault == "netem" else None,
                   "host_veth": veth, "steps": "events.jsonl (kind=fault_step)"})
        py = sys.executable
        procs.append(subprocess.Popen([py, "-m", "harness.collector", str(rdir / "config.json")]))
        procs += [subprocess.Popen([py, "-m", "harness.client", str(rdir / "config.json"), str(k)])
                  for k in range(args.workers)]
        ev("load_started", t0_ns=cfg["t0_ns"])
        proxy_snapshot(ev, "load_started")
        if args.fault != "none":
            fault_applied = True
            record["fault"]["applied"] = inject(args, cfg, plan, veth, ev)
        for p in procs:
            p.wait(timeout=args.duration + 120)
            if p.returncode != 0:
                notes.append(f"{' '.join(map(str, p.args[2:]))} exited {p.returncode}")
        ev("load_finished")
        proxy_snapshot(ev, "load_finished")
        if fault_applied:
            try:
                clear_fault(args, plan, veth, baseline_cpus, ev)
                fault_applied = False
            except Exception:  # noqa: BLE001 - retried in finally; teardown removes it anyway
                notes.append("fault clear failed: " + traceback.format_exc())
        save_logs(rdir, notes)
        record["checks"] = finalize(rdir, cfg, notes)
    except BaseException:
        notes.append(traceback.format_exc())
        raise
    finally:
        try:
            if fault_applied and plan:
                try:
                    clear_fault(args, plan, veth, baseline_cpus, ev)
                except Exception:  # noqa: BLE001
                    notes.append("fault clear failed: " + traceback.format_exc())
            for p in procs:  # let children write their files before killing them
                try:
                    p.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    p.kill()
            if BACKEND == "process" and "checks" not in record and procctl.LOG_DIR.exists():
                try:  # a failed run: teardown below removes the live logs, so keep them
                    save_logs(rdir, notes)
                except Exception:  # noqa: BLE001
                    notes.append("logs not saved: " + traceback.format_exc())
            t = time.monotonic()
            try:
                cluster.teardown()
            except Exception:  # noqa: BLE001
                notes.append("teardown failed: " + traceback.format_exc())
            record["teardown_s"] = round(time.monotonic() - t, 2)
        finally:
            record["finished_wall"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            (rdir / "run.json").write_text(json.dumps(record, indent=1, default=str))
            if caff:
                caff.terminate()
            print(rdir)


if __name__ == "__main__":
    main()
