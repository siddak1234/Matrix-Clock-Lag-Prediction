# Lab notebook

One dated entry per session, oldest first: what ran, what changed, what was learned, what's next. Runs are referred to by run ID, and each run has its own run.json.

## 2026-12-07 to 08: proposal and research

- **Ran:** nothing on the testbed.
- **Changed:**
  - Added the original proposal.
  - Ran a fact-checked research review of it: 10 streams, 225 findings. The 97 load-bearing findings were checked against their sources.
  - Results are in [research/](../research/).
- **Learned:**
  - The proposal never defined lag.
  - Given complete logs, the N×N×N tensor holds nothing a central model couldn't compute (our derivation).
  - Simple baselines are strong.

## 2026-12-08: decision record

- **Ran:** nothing.
- **Changed:** wrote and fact-checked the draft v2 proposal and decision record in the planning doc. The author decided:
  - the goal: warn before a fault is felt;
  - a fault-warning label;
  - prediction at the cluster level;
  - the ranked fault list;
  - etcd as the main line;
  - the warning thresholds and the pass rule.
- **Learned:** on etcd the matrix collapses to the leader's view of each follower. Testing what a matrix adds needs a multi-origin service, so that study is parked.

## 2026-12-09: plan approved, repo docs

- **Ran:** nothing.
- **Changed:**
  - The author approved the plan.
  - Added [plan.md](plan.md), [phases.md](phases.md), a draft [pass-rule.md](pass-rule.md) and this notebook.
  - Marked research/synthesis.md as background.
  - Committed and pushed the docs to GitHub (Phase 0 done).
- **Learned:** some points must be settled before the runs they affect. They are listed in phases.md and pass-rule.md. The most consequential:
  - the impact line if the 99th percentile is used;
  - netem's scope;
  - a network reading for the network-delay baseline;
  - the false-alarm test.
- **Next:** Phase 1: the netem check, the harness and one smoke run.

## 2026-12-09: Phase 1 (setup)

- **Ran:**
  - the netem test and the CPU-limit test;
  - the sustained-rate test (250 to 8,000 req/s, with a 40 s hold per step);
  - three short test runs;
  - two smoke runs. The second, `data/runs/20261209-223401-smoke-s1`, used the final code.
- **Changed:**
  - Added the harness (`harness/`), the tc image (`docker/tc/`) and the pinned Python environment (`requirements.txt`).
  - Decisions D1 to D9 are in [phases.md](phases.md), Phase 1. The two settled by evidence:
    - the network delay covers all of the member's traffic in both directions;
    - `--snapshot-count` is 1,000,000.
  - Filled the fault and baseline-reading blanks in [pass-rule.md](pass-rule.md).
  - Added [phase-1-sources.md](phase-1-sources.md).
- **Learned:**
  - netem works in this Docker Desktop. The kernel's config has it built in, and each side comes out about 0.7 to 1 ms high because the kernel has no high-resolution timers.
  - macOS sometimes wakes a sleeping process tens of ms late (worst seen: 71 ms). The load client and collector now stay busy near their send times, and send-lag p99 is about 0.3 ms at 2,000 req/s.
  - The harness on this Mac sustains at least 4,000 writes/s. At 8,000 the client is the limit, with 4 workers and with 8, so the run rate is 2,000 req/s.
  - The independent review found that reading the gap through the published port let the fault's own delay skew the read, which hid a slowed follower's gap. The gap is now read over each member's loopback. 41 confirmed findings were fixed before the smoke runs.
  - In the smoke run, seed 1 slowed follower etcd1 up to 20 ms each way.
    - All 360,000 requests succeeded. No seconds were missing and no snapshot landed mid-run.
    - etcd1's ping rose from 0.1 to about 40 ms, and its gap and its clients' p99 both rose. The other members stayed flat.
    - Whether the gap moves first is not judged here; Phase 2 answers that under its pre-set definitions.
  - Fault-free gaps at 2,000 req/s reached up to 12 entries in a single run. Phase 2 measures the band.
- **Next:**
  - You: change the Docker Desktop settings and plug in AC power. Turn off macOS updates before Phase 3.
  - Phase 2: write down its definitions first, then run 10 fault-free runs and 6 fault runs.
