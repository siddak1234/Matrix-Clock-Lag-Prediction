"""Collector: one process that samples every member once a second.

Usage: python -m harness.collector <config.json>

Each tick (t0 + k seconds) it reads, for each member:
  - etcd's own gauges and counters (/metrics), fetched over the member's
    loopback from its tc helper, which shares the member's network namespace.
    This path never crosses the netem qdiscs, so the fault cannot delay the
    read itself and skew the gap (a review finding: reading through the
    published port put the faulted member's read d to 3d late). The request
    and reply travel over the docker exec stream, and both ends are stamped
    with the Mac clock;
  - Docker's stats API (one-shot): CPU use and CFS throttling.
It also follows each member's log and pings each member continuously; those
lines are stamped when they arrive. Every timestamp is time.monotonic_ns() on
the Mac (D3); durations measured inside the VM (ping times) are kept as values.
Raw samples are written as Parquet; run.py turns them into per-second tables.
"""
import asyncio
import json
import re
import sys
import time
from pathlib import Path

import aiohttp
import pyarrow as pa
import pyarrow.parquet as pq

from .config import DOCKER_SOCK, MEMBER_IP, MEMBERS, PINGER, cname, tc_helper
from .dockerctl import parse_metrics

GAUGES = ("etcd_server_proposals_committed_total", "etcd_server_proposals_applied_total",
          "etcd_server_is_leader", "etcd_server_proposals_pending")
COUNTERS = ("etcd_server_leader_changes_seen_total", "etcd_server_slow_apply_total",
            "etcd_server_heartbeat_send_failures_total", "etcd_server_proposals_failed_total",
            "etcd_disk_wal_fsync_duration_seconds_sum", "etcd_disk_wal_fsync_duration_seconds_count")
WANTED = set(GAUGES + COUNTERS)
SHORT = {n: n.replace("etcd_server_", "").replace("etcd_disk_", "") for n in WANTED}
LOG_CLASSES = ("slow_apply", "slow_fdatasync", "heartbeat_late", "leader_event", "snapshot",
               "other_warn", "other_error")

# Runs inside the member's tc helper: one scrape per token read from stdin.
_NAMES = "|".join(sorted(WANTED))
SCRAPE_LOOP = (f'while read tok; do wget -q -T 1 -O- http://127.0.0.1:2379/metrics 2>/dev/null'
               f' | grep -E "^({_NAMES}) "; echo "@@END $tok"; done')
_PING = re.compile(rb"seq=(\d+) .*time=([\d.]+) ms")


def classify(msg: str) -> str | None:
    if msg.startswith("apply request took too long"):
        return "slow_apply"
    if msg.startswith("slow fdatasync"):
        return "slow_fdatasync"
    if msg.startswith("leader failed to send out heartbeat on time"):
        return "heartbeat_late"
    if any(s in msg for s in ("elected leader", "changed leader", "lost leader", "became leader")):
        return "leader_event"
    if "triggering snapshot" in msg:
        return "snapshot"
    return None


async def sleep_until(t_ns: int, spin_ns: int = 20_000_000) -> None:
    """Sleep, then keep yielding for the last spin_ns: sleeping processes on this
    Mac are sometimes woken tens of ms late (see client.py)."""
    while True:
        wait = t_ns - time.monotonic_ns()
        if wait <= 0:
            return
        await asyncio.sleep((wait - spin_ns) / 1e9 if wait > spin_ns else 0)


class LoopbackScraper:
    """A long-lived 'docker exec -i <tc helper> sh' that scrapes 127.0.0.1:2379."""

    def __init__(self, member: str):
        self.member = member
        self.proc = None

    async def start(self) -> None:
        self.proc = await asyncio.create_subprocess_exec(
            "docker", "exec", "-i", tc_helper(self.member), "sh", "-c", SCRAPE_LOOP,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)

    async def _read_until(self, token: str) -> list:
        lines = []
        while True:
            line = (await self.proc.stdout.readline()).decode(errors="replace")
            if not line:
                raise EOFError("scraper exited")
            if line.startswith("@@END"):
                if line.split()[-1] == token:
                    return lines
                lines = []  # output of an earlier, timed-out request: discard
                continue
            lines.append(line)

    async def scrape(self, token: str) -> dict:
        out = {}
        t_req = time.monotonic_ns()
        try:
            self.proc.stdin.write(f"{token}\n".encode())
            await self.proc.stdin.drain()
            lines = await asyncio.wait_for(self._read_until(token), timeout=0.9)
            vals = parse_metrics("".join(lines), WANTED)
            out = {SHORT[k]: v for k, v in vals.items()}
            missing = sorted(WANTED - set(vals))
            out["metrics_error"] = f"missing {missing}" if missing else None
        except Exception as e:  # noqa: BLE001 - any failure is a missing sample, logged
            out["metrics_error"] = repr(e)[:200]
        out["metrics_req_ns"], out["metrics_arr_ns"] = t_req, time.monotonic_ns()
        return out


async def scrape_stats(dock: aiohttp.ClientSession, m: str) -> dict:
    t_req = time.monotonic_ns()
    out = {}
    try:
        async with dock.get(f"http://docker/containers/{cname(m)}/stats?stream=false&one-shot=true",
                            timeout=aiohttp.ClientTimeout(total=0.9)) as r:
            data = await r.json()
        cpu = data.get("cpu_stats") or {}
        read = data.get("read", "")
        if not cpu or read.startswith("0001-"):
            out["stats_error"] = "empty sample (member stopped?)"
        else:
            thr = cpu.get("throttling_data", {})
            out.update(stats_read=read, cpu_total_ns=cpu["cpu_usage"]["total_usage"],
                       cpu_periods=thr.get("periods"), cpu_throttled_periods=thr.get("throttled_periods"),
                       cpu_throttled_ns=thr.get("throttled_time"), stats_error=None)
    except Exception as e:  # noqa: BLE001
        out["stats_error"] = repr(e)[:200]
    out["stats_req_ns"], out["stats_arr_ns"] = t_req, time.monotonic_ns()
    return out


async def follow_logs(proc, member: str, sink: list, ends: list) -> None:
    while True:
        line = await proc.stdout.readline()
        if not line:
            break
        t = time.monotonic_ns()
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        level = rec.get("level")
        cls = classify(rec.get("msg", ""))
        if cls is None and level in ("warn", "error"):
            cls = f"other_{level}"
        if cls:
            sink.append({"t_ns": t, "member": member, "class": cls, "level": level,
                         "msg": rec.get("msg", "")[:200], "logger": rec.get("logger"),
                         "etcd_ts": rec.get("ts"), "prefix": rec.get("prefix"), "took": rec.get("took")})
    ends.append({"stream": "logs", "member": member, "end_ns": time.monotonic_ns()})


async def follow_ping(proc, member: str, sink: list, ends: list) -> None:
    while True:
        line = await proc.stdout.readline()
        if not line:
            break
        m = _PING.search(line)
        if m:
            sink.append({"t_ns": time.monotonic_ns(), "member": member,
                         "seq": int(m.group(1)), "rtt_ms": float(m.group(2))})
    ends.append({"stream": "ping", "member": member, "end_ns": time.monotonic_ns()})


def _table(rows: list, empty: dict) -> pa.Table:
    """All keys of all rows become columns (from_pylist would keep only row 0's keys)."""
    if not rows:
        return pa.table(empty)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    return pa.table({k: [r.get(k) for r in rows] for k in keys})


async def run(cfg: dict) -> None:
    t0, first, last = cfg["t0_ns"], -cfg["pre_s"], int(cfg["duration_s"]) + cfg["post_s"]
    logs, pings, rows, ends = [], [], [], []
    await sleep_until(t0 + first * 1_000_000_000 - 3_000_000_000)

    scrapers = {m: LoopbackScraper(m) for m in MEMBERS}
    procs, readers = [], []
    for m in MEMBERS:
        await scrapers[m].start()
        lp = await asyncio.create_subprocess_exec("docker", "logs", "-f", "--tail", "0", cname(m),
                                                  stdout=asyncio.subprocess.PIPE,
                                                  stderr=asyncio.subprocess.STDOUT)
        pp = await asyncio.create_subprocess_exec("docker", "exec", PINGER, "ping", "-i", "1", "-w",
                                                  str(last - first + 5), MEMBER_IP[m],
                                                  stdout=asyncio.subprocess.PIPE,
                                                  stderr=asyncio.subprocess.STDOUT)
        procs += [lp, pp]
        readers += [asyncio.create_task(follow_logs(lp, m, logs, ends)),
                    asyncio.create_task(follow_ping(pp, m, pings, ends))]
    started_ns = time.monotonic_ns()

    async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=str(DOCKER_SOCK))) as dock:
        for k in range(first, last + 1):
            t_sched = t0 + k * 1_000_000_000
            await sleep_until(t_sched)
            res = await asyncio.gather(*[scrapers[m].scrape(str(k)) for m in MEMBERS],
                                       *[scrape_stats(dock, m) for m in MEMBERS])
            for i, m in enumerate(MEMBERS):
                rows.append({"tick": k, "member": m, "t_sched_ns": t_sched,
                             **res[i], **res[len(MEMBERS) + i]})
    stopped_ns = time.monotonic_ns()

    for s in scrapers.values():
        if s.proc and s.proc.returncode is None:
            s.proc.kill()
    for p in procs:
        if p.returncode is None:
            p.kill()
    await asyncio.wait(readers, timeout=5)

    out = Path(cfg["run_dir"])
    pq.write_table(_table(rows, {}), out / "collector_raw.parquet")
    pq.write_table(_table(logs, {"t_ns": pa.array([], pa.int64())}), out / "log_events.parquet")
    pq.write_table(_table(pings, {"t_ns": pa.array([], pa.int64())}), out / "ping.parquet")
    # When each log and ping follower ended: one that ends before stopped_ns died early.
    (out / "followers.json").write_text(json.dumps({"started_ns": started_ns, "stopped_ns": stopped_ns,
                                                    "ends": ends}))


def main() -> None:
    cfg = json.loads(Path(sys.argv[1]).read_text())
    asyncio.run(run(cfg))


if __name__ == "__main__":
    main()
