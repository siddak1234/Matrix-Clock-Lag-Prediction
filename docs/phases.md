# Phases and checklist

The approved plan ([plan.md](plan.md)) as a working checklist. Phases 1 to 4 are the plan's steps 1 to 4.

**Status, 9 Dec 2026:** Phases 0 and 1 done (Phase 1 except the items marked "You"); Phase 2 next.

Conventions:

- **Pin:** write the choice down (lab notebook, or [pass-rule.md](pass-rule.md)) before the runs it affects.
- **(bg):** a suggestion from the planning doc's background tab. Not in force until adopted.
- **(our reasoning):** not from a source; the runs check it.

## Every session

- [ ] A dated entry in [lab-notebook.md](lab-notebook.md): what ran, what changed, what was learned, what's next.
- [ ] Every run writes a run.json. A run without one does not count.
- [ ] Mac on AC power and kept awake (`caffeinate`), Low Power Mode off, nothing heavy running (bg).

## Phase 0: plan and repo (9 Dec 2026)

- [x] Plan approved on 9 Dec 2026: [plan.md](plan.md).
- [x] Pass rule decided on 8 Dec 2026: [pass-rule.md](pass-rule.md), a draft until it is frozen before Phase 3.
- [x] Repo docs added: README, plan, this checklist, pass-rule draft, lab notebook.
- [x] Committed and pushed to GitHub (9 Dec 2026).

## Phase 1: setup (plan step 1): done 9 Dec 2026, except the items marked "You"

**Exit met:** the clock gap and client latency are read every second for all 3 members. The smoke run `data/runs/20261209-223401-smoke-s1` worked end to end: 360,000 of 360,000 requests succeeded, no seconds are missing and no snapshot landed mid-run.
**Stop rule:** not triggered. etcd's own committed and applied gauges give the gap.

**Decisions**

| # | Decision | Outcome |
| --- | --- | --- |
| D1 | Docker Desktop | Kept at 4.65.0 (Engine 29.2.1, VM kernel 6.12.76); not updated |
| D2 | etcd | v3.6.17, pinned by digest `sha256:f84fa13d…` |
| D3 | Where the harness runs | All on the Mac, on one clock (`time.monotonic_ns`) |
| D4 | Cluster per run | A fresh cluster every run: about 1.6 s to start and 1.2 s to tear down |
| D5 | Requests | Writes only: `POST /v3/kv/put` through etcd's JSON gateway, 10,000 keys, 128-byte values |
| D6 | Network delay | All of the member's traffic, both directions: netem on its `eth0` and on the host-side veth. Severity is the one-way delay per side, in whole ms. Chosen for realism before any lead was measured |
| D7 | Run data | `data/` in the repo, git-ignored. Since 10 Dec 2026 it is a link to `~/mclp-data.noindex`, outside the iCloud-synced Desktop and skipped by Spotlight, so runs don't upload or index their files; the harness code is unchanged |
| D8 | tc image | `mclp-tc:1`: Alpine 3.25 with iproute2-tc 7.3.0 |
| D9 | Snapshot interval | `--snapshot-count 1000000`. A run writes about 400,000 entries, and run.py refuses anything below rate × (duration + 20 s) |

**Checklist**

- [ ] **You, in Docker Desktop Settings:**
  - turn off "Automatically update components" and Resource Saver;
  - confirm the VM's resources: it runs with 8 CPUs and 8 GiB.
- [ ] **You, before Phase 2:** plug in AC power. run.py refuses non-test runs on battery.
- [ ] **You, before Phase 3:** turn off automatic macOS updates for the run nights.
- [x] **Environment:** versions, power state and a fingerprint of the harness code are recorded in every run.json. The Python environment is pinned in `requirements.txt`.
- [x] **Images:** the etcd v3.6.17 digest matches the verified one; the tc image is built.
- [x] **Cluster:** 3 members on `mclp-net` (172.28.0.0/24), with client ports 23791–23793 bound to 127.0.0.1. All members are healthy with one leader about 0.5 s after start.
- [x] **Netem test:** 10 ms per side raised ping by about 10.7–10.9 ms on either side alone and 22.2 ms with both. 25 ms on both sides raised it by 52.6 ms, with no drops. **The fault is the network-delay ramp.**
- [x] **CPU fallback:** a 0.1 CPU limit read back exactly and throttled 70 of 70 periods, then was restored. The ramp is geometric, so the limit tightens through the whole ramp.
- [x] **Load client:** open loop on 4 worker processes. The client keeps yielding near each send instead of sleeping, because macOS woke sleeping processes up to 71 ms late. Send-lag p99 is about 0.3 ms at 2,000 req/s.
- [x] **Sustained rate** (rule written down before measuring): 4,000 req/s held. 8,000 was limited by the client on this Mac, so 4,000 is a lower bound. **The run rate is 2,000 req/s** (`data/checks/rate-summary.json`).
- [x] **Collector:** every second it reads each member's gauges over that member's loopback (`127.0.0.1`), which the delay never touches. It also reads CPU use and throttling from Docker's stats API, follows the logs and pings each member.
- [x] **Fault injector:** picks a member at random, starts 30–60 s into the run, and ramps over 60–120 s in 1 s steps, upward only. Every step is read back and retried if it fails.
- [x] **Run script:** writes run.json, the tables and the logs, tears down on every path, and allows only one harness job at a time.
- [x] **Code review:** three reviewers and three skeptics. They raised 46 findings and confirmed 41, all now fixed. The high one: the gap was read through the fault's own delay, which hid a slowed follower's gap.
- [x] **Smoke run:** `data/runs/20261209-223401-smoke-s1` with its plot `run.png`. Sources for the facts above are in [phase-1-sources.md](phase-1-sources.md).
- [x] **Notebook entry.**

## Phase 2: lead check (step 2): pinned 10 Dec 2026, before any Phase 2 run

**Exit (plan):** pass if, in at least 4 of the 6 fault runs, the clock gap leaves its fault-free band at least 10 s before impact.
**If not:** slow the ramp once and repeat. If there is still no lead, stop and report it (Phase 5).
This step also fixes the ramp's top severity and the latency target.

**Pins** (approved by the author on 10 Dec 2026; code: `analysis/leadcheck.py`, schedule: `harness/schedules/phase2.json`)

| # | Question | Pinned answer |
| --- | --- | --- |
| P1 | Which gap | The cluster gap G: each second, the largest of the 3 members' gaps. Each member's gap, including the faulted member's own, is reported but never decides |
| P2 | Band | U = the largest G over ticks 30–180 in the 10 valid fault-free runs. Only upward exits count |
| P3 | Leaves the band | The first tick k after the fault begins with G(k−1) ≤ U and G(k), G(k+1), G(k+2) all above U, dated at k. An excursion already under way when the fault begins is not credited; the next fresh crossing is |
| P4 | Warm-up | 30 s: the band uses ticks 30–180, and the target uses requests sent in [30, 180) s |
| P5 | Fault begins | t1 = when the first delay step takes effect (its `t_after_ns`). Exits and impact are searched from the first whole second after t1 |
| P6 | Impact | The first second k after the fault begins, up to the run's length, whose trailing 10 s window (requests sent in [k−10, k)) has at least 1.44% of requests over the target. All members count, and failed requests count as over. Crossings before the fault are reported and never invalidate a run |
| P7 | Target and stability | The target is the pooled fault-free 99.9th percentile of requests sent in [30, 180) s, with failures as +inf. It is unstable if, with each run held out and the target taken from the other 9, any held-out window ending at 40–180 s reaches the line. Then the 99th percentile is used with a 14.4% line, under the same test. If that also fails, stop before any fault run |
| P8 | Lead | Lead = impact − exit. A run leads if both exist and the lead is at least 10 s. No impact, no exit, or an exit after impact means no lead. Also reported: the delay at exit and at impact, the room (impact − t1), the faulted member's own-gap lead, the ping lead, and the lead − 2 s |
| P9 | "Most" | At least 4 of the 6 valid fault runs. Invalid runs are rerun, never dropped |
| P10 | Top delay (C1) | 20 ms one-way per side: the smoke-run value, set before any lead was seen. It never changes for any reason involving the gap. A run with no impact counts as no lead |
| P11 | Ramp and the one slowdown | Start 30–60 s, ramp 60–120 s, 180 s runs. The one slowdown doubles the ramp (`--ramp-scale 2`, 120–240 s) in 300 s runs, with the same seeds, band and target. Each batch is judged alone |
| P12 | Seeds and roles (C2) | Fault seeds 101, 109, 102, 103, 110, 104, in that order. Expected: 2 leader faults (etcd2) and 4 follower faults, because etcd2 led all 5 runs so far. A run whose actual role differs is kept and analysed by its actual role. This departs from "one member, chosen at random" (approved). Fault-free runs use labels 201–210. Seed 1 is retired, and Phase 3 seeds start at 3001 |
| P13 | Invalid runs | Only harness or environment problems, never an outcome: a non-zero exit; failure notes; request rows ≠ scheduled; send-lag p99 > 1 ms, any client stall over 100 ms, or any 10 s window with 100 or more sends over 10 ms late (stalls that could fake impact; send times only, never latency); any missing or late second; an etcd snapshot; wall and monotonic clocks > 1 s apart; an environment pin not met at the start or the end of the run; data-producing code, the batch runner, the schedule or the macOS build differing from the phase reference, which the first batch stores; failed or short fault steps; or netem drops. Rerun once with the same seed. A second invalid run in a slot, or 3 in a batch, stops the batch. An interrupted run counts as an invalid attempt, and a batch resumes where it stopped |
| P14 | Guard | If 2 or more fault runs leave the band before their fault begins (a fresh exit dated 31 s to floor(t1), by the P3 rule), the batch cannot pass |
| P15 | Ping | Ping band = the largest ping RTT over ticks 30–180 in the fault-free runs, over all members. The same exit rule gives a ping lead, which is reported only |
| P16 | Order and blinding | Commit 1 (pins and code), then batch A, then the baseline numbers, then commit 2 (pushed), then batch B (the runner prints only validity verdicts), then the analysis, run once, then batch C only by rule, then the close-out commit. Any later change is logged as a deviation, and the original result is kept |
| P17 | Smoke runs | Never Phase 2 evidence. Their provisional look is on record in the lab notebook (10 Dec 2026) |

**Prerequisites** (approved 10 Dec 2026; the batch runner refuses to start until the checkable ones are met)

- [x] AC power, with Low Power Mode off.
- [x] Docker Desktop's Kubernetes is off (checked 10 Dec 2026: 0 containers in the VM).
- [x] Docker Desktop's "Automatically update components" and Resource Saver are off (confirmed by the author 10 Dec 2026; this can't be checked from here).
- [x] macOS automatic install: stays on, by the author's decision (10 Dec 2026). It is recorded in every run. A restart during a run makes that run invalid, and it is redone under P13. If an update changes the macOS build mid-phase, the batch runner refuses to continue: Phase 2 can then go on only by redoing batch A under a new reference, logged as a deviation.

**Checklist**

- [ ] Commit 1: the pins, `run.py --ramp-scale`, `harness/batch.py`, `analysis/leadcheck.py` (its self-test passes), the schedule, and the Phase 3 model packages. One test run through the batch runner was valid, and it is not analysed.
- [ ] If Kubernetes was turned off: rerun the 6-minute sustained-rate check to confirm that 2,000 req/s is still about half.
- [ ] Batch A: 10 fault-free runs.
- [ ] Baseline: the target, the stability test, the line, band U and the ping band. Then commit 2, pushed before any fault run.
- [ ] Batch B: 6 fault runs. Then `analysis.leadcheck lead` decides.
- [ ] If B does not pass: batch C, then the decision.
- [ ] Close-out: the decision table and figures stay in `data/`. Record the notebook entry, the real time per run, and Phase 3's recomputed time, then commit.

## Phase 3: main run (step 3, one night, about 9 hours)

**Exit:** pass or fail against the rule, scored once on the held-out runs. Either way, go to Phase 5.

**Freeze before the night (one commit)**

- [ ] Run schedule from a fixed seed, assigned by run ID:
  - 90 fault runs: 60 to train and validate, 30 held out.
  - 4.5 fault-free hours: 3 held out.
  - **Pin** the train/validation split of the 60 runs, how fault-free time is cut into runs, and the run order (interleaved at random).
- [ ] [pass-rule.md](pass-rule.md) complete, with every blank filled.
- [ ] Scoring script tested on Phase 2 data. Phase 2 runs are never test runs.
- [ ] Commit, and put the commit hash in the notebook. Nothing in the freeze changes after this.

**Run**

- [ ] The night's runs.
- [ ] Next morning, check that every run has a run.json and no missing seconds. Handle failed runs by the pinned rule.

**Train and score**

- [ ] Baselines: client-latency threshold, machine-reading threshold and random score. Set their thresholds, hold times and reset times on validation runs only.
- [ ] Gradient-boosted trees on the full input set, with its threshold set on validation runs only.
- [ ] Score the held-out runs once, for pass or fail. Notebook entry with the scoring commit.
- [ ] Then retrain on clock inputs only, logs only and machine readings only. Report these beside the main result, not as the pass.

## Phase 4: additions (step 4, only if Phase 3 passes; one per night)

- [ ] Choose each addition after Phase 3, from what it showed.
- [ ] First addition: a fault the model never trained on (CPU slowdown if the first fault was network delay). Score the Phase 3 model on it unchanged.
- [ ] Each night gets its own schedule, held-out runs fixed beforehand, and a notebook entry.

## Phase 5: write-up (after Phase 3, or wherever the plan stops)

- [ ] Report: the question, the setup, what each step measured, the result against the rule, and the limits. A negative result is reported in full.
- [ ] Data:
  - run.json and tables for every run, with a data card (what was injected and when, the hardware, known limits);
  - **pin** licences for code and data before any release (bg).
- [ ] Code: the harness, the pass-rule file, the scoring script, and one command that re-scores from the released data (bg).
- [ ] No claim of being first until the novelty search is done (bg, still open).

## Parked: back only if Phase 3 passes

- 5-member clusters
- a Kubernetes-shaped workload
- the NSDI'25 fault grid
- more faults and shapes
- long runs for the stock alert
- a fresh test set
- pretrained models
- the matrix-clock study on a purpose-built service
- unseen hardware
