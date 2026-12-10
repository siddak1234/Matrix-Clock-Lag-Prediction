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
| D7 | Run data | The git-ignored `data/` folder inside the repo. This replaces "outside the repo": it is just as private and keeps paths simple |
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

## Phase 2: lead check (step 2, about 1 hour, plots only)

**Exit:** in most of the 6 fault runs, the clock gap leaves its fault-free band at least 10 s before impact. This step also fixes the ramp's top severity and the latency target.
**If not:** slow the ramp once and repeat. If there is still no lead, stop and report it (Phase 5).

**Pin before the runs**

- [ ] Which gap: plot each member's gap and the cluster maximum. Pin which one the lead is measured on.
- [ ] What "leaves the band" means: the first second outside the fault-free range, or the first of 3 consecutive seconds outside (bg).
- [ ] How many warm-up seconds at the start of each run are excluded.
- [ ] "Most" of the 6 runs means at least 4.
- [ ] What makes the 99.9th percentile "unstable", as a number. That is the trigger for using the 99th.
- [ ] The starting ramp top severity, taken from the smoke run.

**Runs and checks**

- [ ] 10 fault-free runs, giving:
  - each member's gap band;
  - the latency target, the fault-free 99.9th percentile.
- [ ] If the 99th percentile is used, set the impact line at 14.4%, the same 14.4× multiple at a 99% objective (bg).
  - Keeping 1.44% would fail: about 8% of fault-free 10 s windows of 1,000 requests would cross it by chance (our derivation, assuming independent requests).
- [ ] 6 fault runs, one plot each: gap per member, client latency, share over target per 10 s window, the machine reading, fault steps, impact time.
- [ ] Lead per run = impact time − the time the gap leaves its band.
  - Also note when a threshold on the machine reading would fire. That baseline sees the fault itself.
- [ ] If most runs show no lead: slow the ramp once (record the new length) and run 6 more fault runs. Still no lead → Phase 5.
- [ ] Record the ramp's top severity, the latency target and the real time per run.
- [ ] Recompute Phase 3's time from the measured run time. If it runs over one night, cut training runs only, never the 30 held-out runs or the 3 held-out fault-free hours.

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
