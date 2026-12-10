# Phase 1: facts the harness relies on, and their sources

Checked on 9 Dec 2026 against primary sources by a checker and a second, independent pass that tried to refute each load-bearing fact. 95 facts were checked: 84 were confirmed, 8 corrected and 3 could not be confirmed. The second pass overturned 2, and both corrections are applied below. "Measured" rows come from this laptop during Phase 1.

## etcd 3.6

| Fact | Source |
| --- | --- |
| v3.6.17 is the latest 3.6 release (18 Nov 2026). 3.7 has been stable since v3.7.0 (8 Jul 2026), and its latest is v3.7.4 | [etcd releases](https://api.github.com/repos/etcd-io/etcd/releases), [CHANGELOG-3.6](https://github.com/etcd-io/etcd/blob/main/CHANGELOG/CHANGELOG-3.6.md), [CHANGELOG-3.7](https://github.com/etcd-io/etcd/blob/main/CHANGELOG/CHANGELOG-3.7.md) |
| Image `gcr.io/etcd-development/etcd:v3.6.17` (primary registry) has index digest `sha256:f84fa13d…5e5f`. quay.io builds have different digests | v3.6.17 release notes; gcr.io manifest. Measured: `docker pull` returned the same digest |
| The image is distroless (`static-debian13`): no shell, no `tc`, no entrypoint. Its command is `/usr/local/bin/etcd`, and `etcdctl` and `etcdutl` are in `/usr/local/bin` | [Dockerfile at v3.6.17](https://github.com/etcd-io/etcd/blob/v3.6.17/Dockerfile), [distroless README](https://github.com/GoogleContainerTools/distroless) |
| The default `--snapshot-count` is 10,000 in 3.6 (100,000 in 3.5) | [server.go line 80, v3.6.17](https://github.com/etcd-io/etcd/blob/v3.6.17/server/etcdserver/server.go), CHANGELOG-3.6 |
| The JSON gateway is on by default on the client port: `POST /v3/kv/put`, `/v3/kv/range` and `/v3/maintenance/status`, with base64 keys and values | [embed/config.go, v3.6.17](https://github.com/etcd-io/etcd/blob/v3.6.17/server/embed/config.go), [gateway docs v3.6](https://etcd.io/docs/v3.6/dev-guide/api_grpc_gateway/) |
| `etcd_server_proposals_committed_total` and `etcd_server_proposals_applied_total` are gauges, despite the `_total` names. They hold the commit index this member knows and its applied index | [metrics.go](https://github.com/etcd-io/etcd/blob/release-3.6/server/etcdserver/metrics.go); [raft.go `start()`](https://github.com/etcd-io/etcd/blob/release-3.6/server/etcdserver/raft.go) |
| A follower learns the commit index only from the leader's messages, so the cluster's newest committed index is the maximum across members. This is derived from the code, not documented | [raft v3.6.0 raft.go](https://github.com/etcd-io/raft/blob/v3.6.0/raft.go) |
| The status call returns `raftIndex` ("current raft committed index") and `raftAppliedIndex` | [rpc.proto](https://github.com/etcd-io/etcd/blob/release-3.6/api/etcdserverpb/rpc.proto) |
| `etcd_server_is_leader` (gauge) and `etcd_server_leader_changes_seen_total` (counter) exist | metrics.go (above) |
| The logs are zap JSON on stderr at info level. Above 100 identical lines per second the logger keeps only every 100th | [config_logging.go](https://github.com/etcd-io/etcd/blob/v3.6.17/server/embed/config_logging.go) |
| Warnings: "apply request took too long" above `--warning-apply-duration` (100 ms); "slow fdatasync" above 1 s (hard-coded); "leader failed to send out heartbeat on time" when the gap between heartbeats exceeds 2 × the heartbeat interval | [txn/util.go](https://github.com/etcd-io/etcd/blob/v3.6.17/server/etcdserver/txn/util.go), [wal.go](https://github.com/etcd-io/etcd/blob/v3.6.17/server/storage/wal/wal.go), raft.go (above) |
| The peer round-trip metric probes every 4 s but records only every 30 s while healthy, which is too slow for a 1 s series | [probing_status.go](https://github.com/etcd-io/etcd/blob/release-3.6/server/etcdserver/api/rafthttp/probing_status.go) |
| The v2 stats endpoint (the leader's per-follower view) is removed in 3.6 | CHANGELOG-3.6; [3.6 upgrade guide](https://etcd.io/docs/v3.6/upgrades/upgrade_3_6/) |
| Static bootstrap flags; `--initial-advertise-peer-urls` must match `--initial-cluster` | [clustering guide v3.6](https://etcd.io/docs/v3.6/op-guide/clustering/) |

## Docker Desktop, netem and CPU limits

| Fact | Source |
| --- | --- |
| Docker Desktop 4.65.0 ships Engine 29.2.1 and VM kernel 6.12.76-linuxkit. Its kernel has netem, prio, sfq and u32 built in, has no IFB, and runs at HZ = 1000 without high-resolution timers, so delays round up by up to 1 ms | Read from the installed kernel image's embedded config, 9 Dec 2026. Measured: `docker info` |
| `--network container:<name>` joins a container's network namespace. `tc` needs `NET_ADMIN`, which is not in Docker's default capabilities | [Docker networking](https://docs.docker.com/engine/network/#container-networks), [runtime privileges](https://docs.docker.com/engine/containers/run/#runtime-privilege-and-linux-capabilities) |
| netem shapes outgoing traffic only | [tc-netem(8)](https://man7.org/linux/man-pages/man8/tc-netem.8.html) |
| Lowering a netem delay mid-run reorders queued packets, so the ramp only steps upward | `sch_netem.c`, Linux v6.12.76 |
| On Alpine 3.25, `tc` is in `iproute2-tc` and `ping` is built into BusyBox | [Alpine packages](https://pkgs.alpinelinux.org/contents?file=tc&branch=v3.25&arch=aarch64) |
| `docker update --cpus X` applies live and sets cpu.max to X × 100 ms per 100 ms. X runs from 0.01 to the VM's CPU count. Docker's own test of this path is skipped on cgroup v2, so the value must be read back | [docker container update](https://docs.docker.com/reference/cli/docker/container/update/), [resource constraints](https://docs.docker.com/engine/containers/resource_constraints/), moby source |
| A one-shot stats call (`stream=false&one-shot=true`) returns immediately with `cpu_stats.throttling_data`, taken from cgroup v2 cpu.stat | [Engine API v1.53](https://docs.docker.com/reference/api/engine/version/v1.53.yaml), moby source |
| Docker Desktop: VM memory defaults to 50% of the Mac's. Resource Saver stops the VM after 5 minutes with no containers. In 4.65.0, "Automatically update components" is on by default | [Desktop settings](https://docs.docker.com/desktop/settings-and-maintenance/settings/), [Resource Saver](https://docs.docker.com/desktop/use-desktop/resource-saver/) |
| On Engine 29.2.1 containers share the VM's CLOCK_MONOTONIC, which is a different clock from the Mac's | [moby oci defaults, docker-v29.2.1](https://github.com/moby/moby/blob/docker-v29.2.1/daemon/pkg/oci/defaults.go) |

## Mac and Python

| Fact | Source |
| --- | --- |
| On macOS, `time.monotonic()` is one clock for all processes (mach_absolute_time), and it stops while the Mac sleeps | [Python time docs](https://docs.python.org/3.13/library/time.html#time.monotonic), [mach_absolute_time](https://developer.apple.com/documentation/kernel/1462446-mach_absolute_time) |
| `caffeinate -i` blocks idle sleep, including on battery; `-s` works only on AC power | `man caffeinate` |
| `etcd3` (python-etcd3) has had no release since 2020. httpx 0.28.1 doesn't declare Python 3.13 support; aiohttp 3.13.5 does | [PyPI etcd3](https://pypi.org/project/etcd3/), [PyPI httpx 0.28.1](https://pypi.org/project/httpx/0.28.1/), [PyPI aiohttp 3.13.5](https://pypi.org/project/aiohttp/3.13.5/) |
| Automatic macOS updates are on: `AutomaticallyInstallMacOSUpdates = 1` | Read with `defaults read /Library/Preferences/com.apple.SoftwareUpdate`, 9 Dec 2026 |

## Measured on this Mac in Phase 1

| Measurement | Result |
| --- | --- |
| netem, 10 ms on etcd1 | Ping 0.26 ms → 10.9 ms (outgoing side), 11.2 ms (incoming side), 22.4 ms (both sides); 25 ms on both sides → 52.9 ms; no drops; 0.17 ms after clearing |
| CPU limit on etcd1 | 0.1 set and read back as 100,000,000 nanoCPUs. All 70 of 70 periods throttled, 0.099 cores used, etcd1's p99 latency went from 4.4 to 55 ms. Restored to 8 and read back |
| Timer wake-ups (a 5 ms asyncio sleep, repeated) | Sleeping: p50 1.1–1.35 ms late, worst 18–71 ms. A busy process was never paused for more than 2.3 ms. With the client yielding instead of sleeping, the worst was 0.11 ms, at about 23% of one core |
| Sustained write rate (fresh 3-member cluster, client on the Mac, rule written down before measuring) | 250 to 4,000 req/s held, with no errors and stable latency (median 1.5 to 5.8 ms). 8,000 failed because the client was the limit, with 4 workers and with 8, so 4,000 is a lower bound. Run rate: 2,000 req/s with 4 workers (`data/checks/rate-summary.json`) |
| Reading gauges over each member's loopback (via its tc helper and a long-lived `docker exec`) | About 5 ms per read after the first. Over a 180 s run, the 3 members' reads were at most 5–7 ms apart (median 1.3 ms) |
