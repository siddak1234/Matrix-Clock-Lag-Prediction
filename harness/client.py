"""Open-loop load client: one worker process.

Usage: python -m harness.client <config.json> <worker index>

Requests are scheduled at fixed times (rate from the config) whatever earlier
responses did, so slow responses never delay later sends. Latency is measured
from each request's intended send time, which keeps stalls in the record
(no coordinated omission). Worker k of n sends requests k, k+n, k+2n, ...;
request i goes to member i mod 3, so load is spread evenly.

Each request is a write: POST /v3/kv/put through etcd's JSON gateway (on by
default in 3.6), with base64 key and value. Times are time.monotonic_ns() on
the Mac, the one clock every harness process uses (D3).
"""
import asyncio
import base64
import json
import resource
import sys
import time
from pathlib import Path

import aiohttp
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .config import MEMBERS, client_url

STATUS_UNSENT, STATUS_TIMEOUT, STATUS_CONN_ERROR = -2, -1, -3

# On this Mac a sleeping process is sometimes woken 10-70 ms late (measured
# 9 Dec 2026: a 5 ms asyncio.sleep had p50 1.1 ms and max 18-71 ms lateness),
# while a busy process is never paused for more than ~2 ms. So within SPIN_NS
# of the next send the loop keeps yielding (sleep(0)) instead of sleeping:
# lateness fell to p99 0.03 ms, max 0.11 ms, for ~23% of one core.
SPIN_NS = 50_000_000


async def wait_until(t_ns: int, spin_ns: int = SPIN_NS) -> None:
    while True:
        wait = t_ns - time.monotonic_ns()
        if wait <= 0:
            return
        await asyncio.sleep((wait - spin_ns) / 1e9 if wait > spin_ns else 0)


async def run(cfg: dict, worker: int) -> None:
    rate, duration, t0 = cfg["rate"], cfg["duration_s"], cfg["t0_ns"]
    nworkers = cfg["workers"]
    # The spin window is a run setting: 50 ms suits the Mac (above); a host with few
    # CPUs and punctual wake-ups can use a shorter one and leave the CPU to etcd.
    spin_ns = int(cfg.get("spin_ms", SPIN_NS / 1e6) * 1e6)
    n_total = int(round(rate * duration))
    idx = np.arange(worker, n_total, nworkers, dtype=np.int64)
    intended = t0 + np.round(idx * 1e9 / rate).astype(np.int64)
    member = (idx % len(MEMBERS)).astype(np.int8)
    n = len(idx)
    sent = np.zeros(n, np.int64)
    done = np.zeros(n, np.int64)
    status = np.full(n, STATUS_UNSENT, np.int16)

    urls = [client_url(m, "/v3/kv/put") for m in MEMBERS]
    keyspace, vbytes = cfg["keyspace"], cfg["value_bytes"]
    timeout = aiohttp.ClientTimeout(total=cfg["request_timeout_s"])
    connector = aiohttp.TCPConnector(limit=0, force_close=False)

    async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
        inflight = set()

        async def one(j: int) -> None:
            i = int(idx[j])
            body = {"key": base64.b64encode(f"k{i % keyspace:07d}".encode()).decode(),
                    "value": base64.b64encode(f"{i:012d}".encode().ljust(vbytes, b"x")).decode()}
            sent[j] = time.monotonic_ns()
            try:
                async with session.post(urls[member[j]], json=body) as resp:
                    await resp.read()
                    status[j] = resp.status
            except asyncio.TimeoutError:
                status[j] = STATUS_TIMEOUT
            except aiohttp.ClientError:
                status[j] = STATUS_CONN_ERROR
            done[j] = time.monotonic_ns()

        for j in range(n):
            await wait_until(int(intended[j]), spin_ns)
            task = asyncio.ensure_future(one(j))
            inflight.add(task)
            task.add_done_callback(inflight.discard)
        if inflight:
            await asyncio.wait(inflight, timeout=cfg["request_timeout_s"] + 2)

    table = pa.table({"i": idx, "worker": np.full(n, worker, np.int8), "member": member,
                      "intended_ns": intended, "sent_ns": sent, "done_ns": done, "status": status})
    pq.write_table(table, Path(cfg["run_dir"]) / f"requests_w{worker}.parquet")


def main() -> None:
    # One socket per in-flight request: raise the open-file limit, which launchd
    # sets to 256 for programs started from Terminal (10240 = macOS OPEN_MAX).
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (max(soft, min(hard, 10240)), hard))
    cfg = json.loads(Path(sys.argv[1]).read_text())
    asyncio.run(run(cfg, int(sys.argv[2])))


if __name__ == "__main__":
    main()
