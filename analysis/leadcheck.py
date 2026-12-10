"""Phase 2 lead check: the pinned definitions (docs/phases.md, Phase 2), applied mechanically.

  python -m analysis.leadcheck selftest
  python -m analysis.leadcheck baseline data/phase2/batch-A.jsonl
  python -m analysis.leadcheck lead data/phase2/batch-B.jsonl

Definitions (pinned before any Phase 2 run):
- Gap: the cluster gap G(k), the largest of the 3 members' gaps at tick k.
- Band: U, the largest G over ticks 30-180 in the 10 valid fault-free runs.
- Leaves the band: the first tick k after the fault begins with G(k-1) <= U and
  G(k), G(k+1), G(k+2) all above U (a fresh crossing, dated at k).
- Fault begins: t1, the t_after_ns of the first fault step; searches start at
  k0 = floor(t1) + 1.
- Impact: the first k >= k0 (k <= run length) whose trailing 10 s window
  (requests labelled k-9..k, i.e. intended send times in [k-10, k)) has at
  least 1.44% of its requests over the target; failed requests count as over.
- Target: the pooled fault-free 99.9th percentile of requests sent in [30, 180)
  s, failures as +inf. It is unstable if, with each run held out in turn and
  the target taken from the other 9 runs, any held-out window ending at 40-180 s
  reaches the line; then the 99th percentile with a 14.4% line is used, under the
  same test; if that fails too, stop before any fault run.
- Lead = impact - exit; a run leads if both exist and the lead is >= 10 s.
- Pass: at least 4 of the 6 valid fault runs lead, and fewer than 2 runs left
  the band before their fault began.
Nothing here reads a run that batch.py marked invalid.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data"
NS = 1_000_000_000
BAND_FROM, BAND_TO = 30, 180          # ticks used for the band, inclusive
TARGET_FROM, TARGET_TO = 30.0, 180.0  # request send times used for the target, [from, to)
WIN = 10                              # impact window, s
LINES = {0.999: (9, 625), 0.99: (18, 125)}  # 1.44% = 9/625, 14.4% = 18/125
LEAD_S, MOST, GUARD = 10, 4, 2
MEMBERS = ("etcd1", "etcd2", "etcd3")


# ---------- pure definitions (tested by selftest) ----------

def fresh_exit(series: dict, u: float, k0: int, k_last: int):
    """First k >= k0 with series[k-1] <= u and series[k..k+2] > u, all present."""
    for k in range(k0, k_last - 1):
        prev, a, b, c = (series.get(k - 1), series.get(k), series.get(k + 1), series.get(k + 2))
        if None in (prev, a, b, c) or any(np.isnan(x) for x in (prev, a, b, c)):
            continue
        if prev <= u and a > u and b > u and c > u:
            return k
    return None


def window_counts(labels: np.ndarray, over: np.ndarray, k_max: int):
    """For each window end k (1..k_max): requests and over-target requests with
    label in [k-9, k]."""
    n_per = np.bincount(labels, minlength=k_max + 1)[: k_max + 1]
    o_per = np.bincount(labels, weights=over.astype(float), minlength=k_max + 1)[: k_max + 1]
    cn, co = np.cumsum(n_per), np.cumsum(o_per)
    n = cn - np.concatenate([np.zeros(WIN), cn[:-WIN]])
    o = co - np.concatenate([np.zeros(WIN), co[:-WIN]])
    return n.astype(int), np.rint(o).astype(int)


def meets_line(o: int, n: int, q: float) -> bool:
    num, den = LINES[q]
    return n > 0 and o * den >= num * n


def pre_fault_exits(series: dict, u: float, k0: int) -> list:
    """Fresh exits dated 31..k0-1, i.e. at or before floor(t1) (P14's window)."""
    return [k for k in range(BAND_FROM + 1, k0) if fresh_exit(series, u, k, k + 3) == k]


def labels_of(t_s: np.ndarray) -> np.ndarray:
    return (np.floor(t_s).astype(int) + 1)


def lat_eff(req: pd.DataFrame) -> np.ndarray:
    return np.where(req["status"].to_numpy() == 200, req["latency_ms"].to_numpy(), np.inf)


def over_target(req: pd.DataFrame, tau: float) -> np.ndarray:
    """Over target: any failed request, or a successful one slower than tau.
    Explicit so that failures count as over even if tau were not finite."""
    ok = req["status"].to_numpy() == 200
    lat = req["latency_ms"].to_numpy()
    return (~ok) | (ok & (lat > tau))


# ---------- data access ----------

def valid_runs(batch_log: Path) -> list:
    rows = [json.loads(x) for x in batch_log.read_text().splitlines() if x.strip()]
    by_slot = {}
    for r in rows:
        if r["valid"]:
            if r["slot"] in by_slot:
                sys.exit(f"{batch_log}: two valid runs for slot {r['slot']}")
            by_slot[r["slot"]] = r
    return [by_slot[s] for s in sorted(by_slot)]


def load_run(run_id: str) -> dict:
    d = DATA / "runs" / run_id
    run = json.loads((d / "run.json").read_text())
    req = pd.read_parquet(d / "requests.parquet", columns=["t_s", "status", "latency_ms", "member"])
    mem = pd.read_parquet(d / "members.parquet", columns=["tick", "member", "gap", "ping_rtt_ms"])
    ev = [json.loads(x) for x in (d / "events.jsonl").read_text().splitlines()]
    return {"id": run_id, "dir": d, "run": run, "req": req, "mem": mem, "ev": ev}


def cluster_gap(mem: pd.DataFrame) -> pd.Series:
    return mem.groupby("tick")["gap"].max(min_count=len(MEMBERS))


def cluster_ping(mem: pd.DataFrame) -> pd.Series:
    return mem.groupby("tick")["ping_rtt_ms"].max(min_count=len(MEMBERS))


# ---------- baseline ----------

def target_of(reqs: list, q: float) -> float:
    vals = np.concatenate([lat_eff(r[(r.t_s >= TARGET_FROM) & (r.t_s < TARGET_TO)]) for r in reqs])
    return float(np.quantile(vals, q))


def crossings(req: pd.DataFrame, tau: float, q: float, k_from: int, k_to: int) -> list:
    sel = req[(req.t_s >= 0)]
    labels = labels_of(sel["t_s"].to_numpy())
    over = over_target(sel, tau)
    n, o = window_counts(labels, over, k_to)
    return [k for k in range(k_from, k_to + 1) if meets_line(int(o[k]), int(n[k]), q)]


def stability(reqs: list, q: float) -> dict:
    per_run = {}
    for i in range(len(reqs)):
        tau_others = target_of(reqs[:i] + reqs[i + 1:], q)
        if not np.isfinite(tau_others):  # over 0.1% (or 1%) failures: cannot be a stable target
            per_run[i] = ["non-finite target"]
            continue
        per_run[i] = crossings(reqs[i], tau_others, q, BAND_FROM + WIN, BAND_TO)
    return {"crossing_windows": {str(i): v for i, v in per_run.items()},
            "stable": all(len(v) == 0 for v in per_run.values())}


def baseline(batch_log: Path) -> dict:
    runs = [load_run(r["run_id"]) for r in valid_runs(batch_log)]
    if len(runs) != 10:
        sys.exit(f"baseline needs 10 valid fault-free runs, found {len(runs)}")
    reqs = [r["req"] for r in runs]
    chosen = None
    tests = {}
    for q in (0.999, 0.99):
        tests[str(q)] = stability(reqs, q)
        if tests[str(q)]["stable"]:
            chosen = q
            break
    out = {"runs": [r["id"] for r in runs], "stability_tests": tests}
    if chosen is None:
        out["decision"] = "STOP: neither the 99.9th nor the 99th percentile is stable (pinned rule)"
        return out
    tau = target_of(reqs, chosen)
    if not np.isfinite(tau):
        out["decision"] = "STOP: the pooled target is not finite"
        return out
    gmax = [cluster_gap(r["mem"]).loc[BAND_FROM:BAND_TO] for r in runs]
    pmax = [cluster_ping(r["mem"]).loc[BAND_FROM:BAND_TO] for r in runs]
    band = float(max(g.max() for g in gmax))
    ping_band = float(max(p.max() for p in pmax))
    num, den = LINES[chosen]
    out.update({
        "percentile": chosen, "target_ms": tau, "target_ms_display": round(tau, 3),
        "impact_line": f"{num}/{den} = {100 * num / den:.2f}%",
        "band_U": band, "band_set_by": runs[int(np.argmax([g.max() for g in gmax]))]["id"],
        "per_run_max_gap": {r["id"]: float(g.max()) for r, g in zip(runs, gmax)},
        "ping_band_ms": ping_band,
        "per_run_p999_ms": {r["id"]: float(np.quantile(lat_eff(rq[(rq.t_s >= TARGET_FROM) & (rq.t_s < TARGET_TO)]), 0.999))
                            for r, rq in zip(runs, reqs)},
        "wall_s_per_run": [json.loads(x)["wall_s"] for x in batch_log.read_text().splitlines() if json.loads(x)["valid"]],
    })
    return out


# ---------- lead ----------

def fault_steps(ev: list, t0: int) -> list:
    return [((e["t_after_ns"] - t0) / NS, e["value"]) for e in ev if e["kind"] == "fault_step"]


def delay_at(steps: list, t: float) -> int:
    v = 0
    for ts, val in steps:
        if ts <= t:
            v = val
    return v


def analyse_run(r: dict, base: dict) -> dict:
    run, req, mem = r["run"], r["req"], r["mem"]
    t0, dur = run["config"]["t0_ns"], int(run["config"]["duration_s"])
    q, tau, u, u_ping = base["percentile"], base["target_ms"], base["band_U"], base["ping_band_ms"]
    steps = fault_steps(r["ev"], t0)
    t1 = steps[0][0]
    k0 = int(np.floor(t1)) + 1
    g = cluster_gap(mem)
    gd = {int(k): float(v) for k, v in g.items()}
    k_last = int(g.index.max())
    exit_k = fresh_exit(gd, u, k0, k_last)
    sel = req[req.t_s >= 0]
    n, o = window_counts(labels_of(sel["t_s"].to_numpy()), over_target(sel, tau), dur)
    impact_k = next((k for k in range(max(k0, WIN), dur + 1) if meets_line(int(o[k]), int(n[k]), q)), None)
    pre_cross = [k for k in range(BAND_FROM + WIN, k0) if meets_line(int(o[k]), int(n[k]), q)]
    pre_exits = pre_fault_exits(gd, u, k0)
    member = run["fault"]["plan"]["member"]
    own = mem[mem.member == member].set_index("tick")["gap"]
    own_exit = fresh_exit({int(k): float(v) for k, v in own.items()}, u, k0, k_last)
    pg = cluster_ping(mem)
    ping_exit = fresh_exit({int(k): float(v) for k, v in pg.items()}, u_ping, k0, k_last)
    fping = mem[mem.member == member].set_index("tick")["ping_rtt_ms"]
    lead = (impact_k - exit_k) if (impact_k is not None and exit_k is not None) else None
    if impact_k is None:
        cls = "no impact"
    elif exit_k is None:
        cls = "no exit"
    elif lead >= LEAD_S:
        cls = "lead >= 10 s"
    elif lead >= 0:
        cls = "lead < 10 s"
    else:
        cls = "exit after impact"
    return {
        "run_id": r["id"], "seed": run["seed"], "member": member,
        "role": run["fault"]["plan"].get("role_at_start"), "start_s": run["fault"]["plan"]["start_s"],
        "ramp_s": run["fault"]["plan"]["ramp_s"], "top_ms": run["fault"]["top"], "t1_s": round(t1, 3),
        "exit_k": exit_k, "impact_k": impact_k, "lead_s": lead, "leads": cls == "lead >= 10 s", "class": cls,
        "room_s": round(impact_k - t1, 2) if impact_k is not None else None,
        "delay_at_exit_ms": delay_at(steps, exit_k) if exit_k is not None else None,
        "delay_at_impact_ms": delay_at(steps, impact_k) if impact_k is not None else None,
        "faulted_ping_at_exit_ms": float(fping.get(exit_k, np.nan)) if exit_k is not None else None,
        "faulted_ping_at_impact_ms": float(fping.get(impact_k, np.nan)) if impact_k is not None else None,
        "confirmed_lead_s": (lead - 2) if lead is not None else None,
        "own_gap_lead_s": (impact_k - own_exit) if (impact_k is not None and own_exit is not None) else None,
        "ping_lead_s": (impact_k - ping_exit) if (impact_k is not None and ping_exit is not None) else None,
        "pre_fault_exits": pre_exits, "pre_fault_crossings": pre_cross,
    }


def lead(batch_log: Path, base_path: Path) -> dict:
    base = json.loads(base_path.read_text())
    runs = [load_run(r["run_id"]) for r in valid_runs(batch_log)]
    if len(runs) != 6:
        sys.exit(f"lead needs 6 valid fault runs, found {len(runs)}")
    rows = [analyse_run(r, base) for r in runs]
    k = sum(r["leads"] for r in rows)
    guard = sum(1 for r in rows if r["pre_fault_exits"])
    passed = k >= MOST and guard < GUARD
    for r, row in zip(runs, rows):
        figure(r, row, base)
    return {"batch_log": str(batch_log), "baseline": str(base_path), "rows": rows, "leads": k,
            "runs_with_pre_fault_exits": guard, "guard_triggered": guard >= GUARD,
            "by_role": {role: sum(x["leads"] for x in rows if x["role"] == role) for role in ("leader", "follower")},
            "decision": "PASS" if passed else "NOT PASSED"}


def figure(r: dict, row: dict, base: dict) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    run, req, mem = r["run"], r["req"], r["mem"]
    t0, dur = run["config"]["t0_ns"], int(run["config"]["duration_s"])
    fig, ax = plt.subplots(5, 1, figsize=(11, 12), sharex=True)
    for m in MEMBERS:
        d = mem[mem.member == m]
        ax[0].plot(d.tick, d.gap, lw=0.8, label=m + (" (faulted)" if m == row["member"] else ""))
        ax[3].plot(d.tick, d.ping_rtt_ms, lw=0.8, label=m)
    g = cluster_gap(mem)
    ax[0].plot(g.index, g.values, color="k", lw=1.4, label="cluster gap G")
    ax[0].axhline(base["band_U"], color="r", ls="--", lw=0.8, label="band U")
    ax[0].set_ylabel("gap (entries)")
    ax[0].legend(fontsize=7, loc="upper left")
    sel = req[req.t_s >= 0]
    n, o = window_counts(labels_of(sel["t_s"].to_numpy()), over_target(sel, base["target_ms"]), dur)
    ks = np.arange(WIN, dur + 1)
    ax[1].plot(ks, 100 * o[ks] / np.maximum(n[ks], 1), lw=1)
    num, den = LINES[base["percentile"]]
    ax[1].axhline(100 * num / den, color="r", ls="--", lw=0.8)
    ax[1].set_ylabel("% over target\n(10 s window)")
    sec = np.floor(sel.t_s).astype(int) + 1
    eff = pd.Series(lat_eff(sel), index=sel.index)
    for m in MEMBERS:
        msk = (sel.member == m).to_numpy()
        p99 = eff[msk].groupby(sec[msk]).quantile(0.99).clip(upper=10_000)
        ax[2].plot(p99.index, p99.values, lw=0.8, label=m)
    ax[2].axhline(base["target_ms"], color="r", ls="--", lw=0.8)
    ax[2].set_yscale("log")
    ax[2].set_ylabel("p99 latency\nper member (ms)")
    ax[3].axhline(base["ping_band_ms"], color="r", ls="--", lw=0.8)
    ax[3].set_ylabel("ping RTT (ms)")
    steps = fault_steps(r["ev"], t0)
    ax[4].step([s for s, _ in steps], [v for _, v in steps], where="post")
    ax[4].set_ylabel("delay (ms/side)")
    for a in ax:
        a.axvline(row["t1_s"], color="k", ls=":", lw=0.8)
        if row["exit_k"] is not None:
            a.axvline(row["exit_k"], color="g", ls="--", lw=0.8)
        if row["impact_k"] is not None:
            a.axvline(row["impact_k"], color="m", ls="--", lw=0.8)
    ax[4].set_xlabel("s since load start (dotted: fault begins; green: gap exit; magenta: impact)")
    fig.suptitle(f"{row['run_id']}  {row['member']} ({row['role']})  ramp {row['ramp_s']} s  "
                 f"top {row['top_ms']} ms  lead {row['lead_s']}  [{row['class']}]", fontsize=9)
    fig.tight_layout()
    out = DATA / "phase2" / "figures"
    out.mkdir(parents=True, exist_ok=True)
    fig.savefig(out / f"{row['run_id']}.png", dpi=100)
    plt.close(fig)


# ---------- selftest ----------

def selftest() -> None:
    # Exit: a one-second spike is ignored; three in a row is an exit dated at the first.
    s = {k: 0.0 for k in range(0, 100)}
    s[40] = 50.0
    assert fresh_exit(s, 10, 31, 99) is None
    for k in (60, 61, 62):
        s[k] = 50.0
    assert fresh_exit(s, 10, 31, 99) == 60
    # An excursion already under way at k0 is not credited; the next fresh crossing is.
    s2 = {k: 0.0 for k in range(0, 100)}
    for k in range(48, 56):
        s2[k] = 50.0
    for k in (70, 71, 72):
        s2[k] = 50.0
    assert fresh_exit(s2, 10, 50, 99) == 70
    # A missing value breaks a run of three, and a crossing whose previous second is
    # missing cannot be shown to be fresh, so it is not credited (conservative).
    # Valid runs have no missing seconds, so this never decides a real run.
    s3 = {k: 0.0 for k in range(0, 100)}
    s3.update({60: 50.0, 61: float("nan"), 62: 50.0, 63: 50.0, 64: 50.0})
    assert fresh_exit(s3, 10, 31, 99) is None
    # Labels: a request at exactly t = 5.0 s belongs to label 6 ([5, 6)).
    assert labels_of(np.array([4.9995, 5.0])).tolist() == [5, 6]
    # Window counts and the integer line: 287 vs 288 of 20,000.
    labels = np.repeat(np.arange(1, 41), 2000)
    for bad, expect in ((287, False), (288, True)):
        over = np.zeros(labels.size, bool)
        idx = np.where(labels == 40)[0][:bad]
        over[idx] = True
        n, o = window_counts(labels, over, 40)
        assert n[40] == 20000 and o[40] == bad
        assert meets_line(int(o[40]), int(n[40]), 0.999) is expect
    # 14.4% line: 2,879 vs 2,880 of 20,000.
    assert not meets_line(2879, 20000, 0.99) and meets_line(2880, 20000, 0.99)
    # Failures count as over target even if the target were not finite.
    df = pd.DataFrame({"status": [200, 500, -1], "latency_ms": [5.0, np.nan, np.nan]})
    assert over_target(df, np.inf).tolist() == [False, True, True]
    assert over_target(df, 4.0).tolist() == [True, True, True]
    # Guard window: exits dated up to k0-1 count, even if their 3 seconds run past t1.
    for start, expect in ((58, [58]), (56, [56]), (59, [])):  # k0 = 59
        s4 = {k: 0.0 for k in range(0, 100)}
        s4.update({start: 50.0, start + 1: 50.0, start + 2: 50.0})
        assert pre_fault_exits(s4, 10, 59) == expect, (start, pre_fault_exits(s4, 10, 59))
    # delay_at uses the last step at or before t.
    assert delay_at([(50.2, 1), (55.0, 2)], 54.9) == 1 and delay_at([(50.2, 1), (55.0, 2)], 55) == 2
    print("selftest passed")


def main() -> None:
    cmd = sys.argv[1]
    out = DATA / "phase2"
    out.mkdir(parents=True, exist_ok=True)
    if cmd == "selftest":
        selftest()
    elif cmd == "baseline":
        res = baseline(Path(sys.argv[2]))
        (out / "baseline.json").write_text(json.dumps(res, indent=1))
        print(json.dumps({k: v for k, v in res.items() if k not in ("stability_tests",)}, indent=1))
    elif cmd == "lead":
        batch_log = Path(sys.argv[2])
        res = lead(batch_log, out / "baseline.json")
        name = batch_log.stem.replace("batch-", "")
        (out / f"decision-{name}.json").write_text(json.dumps(res, indent=1, default=str))
        pd.DataFrame(res["rows"]).to_csv(out / f"leads-{name}.csv", index=False)
        print(json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=1, default=str))
        print(pd.DataFrame(res["rows"])[["run_id", "role", "t1_s", "exit_k", "impact_k", "lead_s", "class",
                                         "delay_at_exit_ms", "delay_at_impact_ms", "ping_lead_s"]].to_string())


if __name__ == "__main__":
    main()
