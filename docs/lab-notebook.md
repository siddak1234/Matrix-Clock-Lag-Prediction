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

## 2026-12-10: Phase 2 pre-registration

- **Ran:** one 30 s test run through the new batch runner (`p2-T-T1-s9001`), valid and never analysed. No Phase 2 data yet.
- **Changed:**
  - The author approved the Phase 2 plan with every recommendation:
    - C1: top delay 20 ms;
    - C2: 2 leader and 4 follower faults through fixed seeds;
    - C3: a 14.4% impact line if the target falls back to the 99th percentile;
    - the remaining pins P1–P17 in [phases.md](phases.md);
    - me making and pushing commit 2 and the close-out commit;
    - pinning the Phase 3 model packages now;
    - run data staying out of git;
    - Kubernetes, component auto-updates, Resource Saver and macOS automatic install all off for Phases 2 and 3.
  - Code added:
    - `--ramp-scale` in run.py (default behaviour unchanged: seed 1 still gives etcd1, 47.076 s, 108.136 s);
    - `harness/batch.py`;
    - `analysis/leadcheck.py`, whose self-test passes;
    - `harness/schedules/phase2.json`.
  - envinfo now records non-harness containers, the macOS install settings, and scikit-learn 1.7.2, scipy 1.16.2, joblib 1.5.2 and threadpoolctl 3.6.0.
  - Corrected the "8% of windows" reason in [pass-rule.md](pass-rule.md), item 1.
- **On record before the pins** (P17, not evidence):
  - On 9 Dec, a provisional lead look at the two smoke runs gave +4 s, and −8 s on the cluster gap (+4 s on the slowed member's own gap). Both runs used seed 1 (follower etcd1, top 20 ms, ramp 108 s), with the band and target each taken from one run's 40 s before the fault. Impact came at 3–4 ms per side.
  - That look was seen before the Phase 2 pins were written. Where it could have steered a pin (which gap, the exit rule, the top delay), the pin takes the side less favourable to a lead.
- **Learned:**
  - **Correction to Phase 1's record.** Docker Desktop's Kubernetes was running inside the experiment's VM throughout Phase 1, unrecorded. Its control plane used about 12–16% of one CPU and 1.2 GiB of memory. Every run now records it.
  - etcd2 won the leader election in all 5 Phase 1 runs.
  - The Docker Desktop CLI (4.65.0) can't turn off Kubernetes, component updates or Resource Saver, so those are the author's.
  - **Host load.** The load re-check with Kubernetes off failed at 1,000 req/s on client send lag (p99 2.15 ms), not on etcd; in Phase 1, 4,000 req/s held. The Mac's load average was 9–11 on 8 cores, from Comet (about 50% CPU), WindowServer (40–55%), Spotlight indexing (`mdworker`, 33%), iCloud sync (`cloudd`, 28%) and the macOS asset downloader (`mobileassetd`, 45%). The run rate stays at 2,000 req/s until a re-check under a quiet host.
  - **Python environment location.** `.venv` (469 MB, 13,924 files) was also inside the iCloud-synced repo. While iCloud processed it, `fileproviderd` used about 52% CPU, and a 30 s test run had send-lag p99 3.4 ms and a 80 ms stall. The environment was rebuilt with identical pinned versions at `~/mclp-venv.noindex`, and `.venv` in the repo is now a git-ignored link to it.
  - **Code review before commit 1** (2 reviewers, each followed by a skeptic). Fixed:
    - the pre-fault guard now counts exits dated in the last 2 s before the fault;
    - failures count as over target explicitly, and the target is stored unrounded;
    - P13 gains a 100 ms cap on client stalls, environment checks at the end of each run, and a phase-wide reference for code and the macOS build;
    - the batch runner resumes after an interruption;
    - P13 also invalidates a run with 100 or more sends over 10 ms late in any 10 s window, so several short client stalls can't add up to fake impact;
    - the phase reference also covers the batch runner and the schedule, and a git failure stops a batch;
    - the analysis refuses two valid runs for one slot and stops on a non-finite target.
    All 7 findings were confirmed by the skeptics. Only test runs existed when these were fixed.
  - **Data location.** iCloud "Desktop & Documents" sync is on and Spotlight indexed run files, so every file a run wrote into the repo was being indexed and uploaded. Run data moved to `~/mclp-data.noindex` (copy verified identical), and `data` in the repo is now a git-ignored link to it. Checked: Spotlight does not index it.
- **Next:**
  - the author changes the settings, and the runner checks them;
  - rerun the rate check with Kubernetes off;
  - batch A, baseline, commit 2, batch B and the decision.
