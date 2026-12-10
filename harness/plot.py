"""Plot one run: clock gap, client latency, ping and fault severity on one time axis.

Usage: python -m harness.plot data/runs/<run_id>     -> writes run.png in that folder
"""
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from .config import MEMBERS  # noqa: E402

NS = 1_000_000_000


def plot(rdir: Path) -> Path:
    run = json.loads((rdir / "run.json").read_text())
    t0 = run["config"]["t0_ns"]
    mem = pd.read_parquet(rdir / "members.parquet")
    sec = pd.read_parquet(rdir / "latency_seconds.parquet")
    events = [json.loads(x) for x in (rdir / "events.jsonl").read_text().splitlines()]
    steps = [e for e in events if e["kind"] == "fault_step"]
    plan = (run.get("fault") or {}).get("plan")

    fig, ax = plt.subplots(4, 1, figsize=(11, 10), sharex=True)
    for m in MEMBERS:
        d = mem[mem.member == m]
        tag = f"{m} (faulted)" if plan and plan["member"] == m else m
        ax[0].plot(d.tick, d.gap, label=tag, lw=1)
        if "ping_rtt_ms" in d:
            ax[2].plot(d.tick, d.ping_rtt_ms, label=tag, lw=1)
    ax[0].set_ylabel("clock gap\n(log entries)")
    ax[0].legend(loc="upper left", fontsize=8)
    allm = sec[sec.member == "all"]
    ax[1].plot(allm.second, allm.p50_ms, label="all p50", lw=1, color="0.5")
    for m in MEMBERS:
        d = sec[sec.member == m]
        tag = f"{m} p99 (faulted)" if plan and plan["member"] == m else f"{m} p99"
        ax[1].plot(d.second, d.p99_ms.clip(upper=10_000), label=tag, lw=1)
    ax[1].set_yscale("log")
    ax[1].set_ylabel("client latency per\nsecond (ms; failures\nshown at 10 s)")
    ax[1].legend(loc="upper left", fontsize=8)
    ax[2].set_ylabel("ping RTT (ms)")
    ax[2].legend(loc="upper left", fontsize=8)
    if steps:
        xs = [(s["t_after_ns"] - t0) / NS for s in steps]
        ax[3].step(xs, [s["value"] for s in steps], where="post")
        ax[3].set_ylabel(f"fault severity\n({steps[0]['unit']})")
    else:
        ax[3].set_ylabel("fault severity\n(none)")
    if plan:
        for a in ax:
            a.axvline(plan["start_s"], color="k", ls="--", lw=0.8)
            a.axvline(plan["start_s"] + plan["ramp_s"], color="k", ls=":", lw=0.8)
    ax[3].set_xlabel("seconds since load start (dashed: fault start; dotted: ramp end)")
    title = f"{run['run_id']}  rate {run['load']['rate']}/s"
    if plan:
        title += (f"  fault {run['fault']['type']} on {plan['member']} ({plan.get('role_at_start')}),"
                  f" top {run['fault']['top']}")
    fig.suptitle(title, fontsize=10)
    fig.tight_layout()
    out = rdir / "run.png"
    fig.savefig(out, dpi=110)
    return out


if __name__ == "__main__":
    print(plot(Path(sys.argv[1])))
