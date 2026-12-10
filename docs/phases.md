# Phases and checklist

The approved plan ([plan.md](plan.md)) as a working checklist. Phases 1 to 4 are the plan's steps 1 to 4.

**Status, 9 Dec 2026:** Phase 0 done; Phase 1 next. Nothing built or measured yet.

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

## Phase 1: setup (step 1, no long runs)

**Exit:** the clock gap and client latency can both be read every second, and one smoke run works end to end.
**Stop if** neither etcd's counters nor its status call give the gap. The signal is then not available from unmodified etcd, and that is the finding.

**Environment**

- [ ] Record the macOS, Docker Desktop and Python versions and the VM's memory and CPUs (memory defaults to 8 GB).
- [ ] A Python environment with pinned packages. No Go, no Kubernetes tools.
- [ ] etcd 3.6 pinned by image digest: 3 members, one container each.
- [ ] Set `--snapshot-count` explicitly and record it. The 3.6 default is 10,000, and a 3-minute run at 100 writes/s makes about 18,000 entries, so a snapshot would land mid-run.

**Netem check (about 5 minutes; decides the fault)**

- [ ] Add a netem delay to one member's network inside Docker's VM, and measure the delay actually achieved.
- [ ] If netem works, the fault is a network-delay ramp. If it fails, the fault is a CPU slowdown: step the member's limit down with `docker update --cpus`.
- [ ] **Pin** netem's scope:
  - Traffic: peer traffic only (port 2380), or all of the member's traffic.
  - Direction: one direction or both. netem shapes outgoing traffic only.
  - Why it matters (our reasoning): clients sending to the slowed member feel the delay directly. A follower whose outgoing traffic alone is delayed still receives entries on time, so its gap may barely move.

**Harness**

- [ ] One script per run: start the cluster, load, collect, inject, tear down. It writes run.json and the data tables.
- [ ] **Pin** either a fresh cluster per run (no state carried over, and the database doesn't grow through the night) or one cluster for the whole night.
- [ ] **Pin** where the client and collector run: as containers inside Docker's VM (one clock, and no port forwarding in the latency path), or on the Mac. Either way, everything is timestamped by one clock.
- [ ] Load client:
  - Open loop at a fixed rate, spread over the 3 members.
  - Logs each request's intended send time, actual send time, member, latency and status.
  - **Pin** the request mix. Only writes move the log index.
- [ ] Measure the rate the fault-free cluster sustains.
  - Set the load to about half of it, and at least 100 req/s.
  - Check that the client's own send lag stays small at that rate.
- [ ] Collector, each member every second:
  - Read `etcd_server_proposals_committed_total` and `etcd_server_proposals_applied_total` from `/metrics`. These are named in the 3.5 metrics reference; confirm them on 3.6.
  - Gap = the newest committed index in the cluster minus the member's applied index.
  - Fallback if `/metrics` fails: etcd's status call. `etcdctl endpoint status` reports the raft index and the applied index; confirm it here.
- [ ] Collector, also every second: etcd log warnings counted per member, plus CPU use and throttling (from Docker's stats API or the container's cgroup `cpu.stat`).
- [ ] If the fault is network delay, also log a network reading. Candidates: ping time to the member, or etcd's peer round-trip metric if it updates often enough.
  - Why: the "machine reading the fault touches" baseline needs one, and the plan's logged list has none.
- [ ] Fault injector:
  - Picks a random member and starts 30 to 60 s into the run.
  - Ramps over 60 to 120 s.
  - Logs each step's time and the member's role (leader or follower).
- [ ] run.json fields:
  - Run: run ID, seed, split, start and end times, failure notes.
  - Fault: type, member and role, start time, ramp length, top severity, achieved delay or CPU limit at each step.
  - Load: rate and request mix.
  - Software: etcd image digest and flags, Docker and VM settings, harness commit.
- [ ] Data tables: one row per request, one row per member per second, and events (fault steps, leader changes).
  - **Pin** the file format.
  - **Pin** where the data lives: outside git, since the repo is public.
- [ ] One smoke run end to end: run.json and tables written, no missing seconds, gap and latency plotted.
- [ ] Notebook entry: the netem result, the fault chosen, the load rate, and anything that failed.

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
