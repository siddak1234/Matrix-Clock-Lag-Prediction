# Research synthesis: Matrix Clock Lag Prediction

> **Background, 9 Dec 2026.** The approved plan is [docs/plan.md](../docs/plan.md). Where this review and the plan differ, the plan wins.

*Written by Claude (Anthropic) on 2026-12-08 from a fact-checked, multi-agent research run on the proposal in this repo. "I" is Claude; "you" is the proposal's author. Sources: [sources.md](sources.md).*

The research is finished. The idea holds up, but not as the proposal frames it. The ten streams produced 225 findings. A separate checker verified the 97 load-bearing ones against their sources and checked the citations of the rest. 52 needed a correction or had no support, and everything below uses the corrected versions. An independent reviewer then critiqued the whole plan. As agreed, I skipped the gap-fill round; the gaps are listed at the end.

## Bottom line

- **The idea holds, the framing doesn't.** The reviewer found two fatal problems: "lag" is never defined, and the N×N×N tensor turns out to be redundant (section 2).
- **Matrix clocks earn their place in one setting:** a server forecasting from its *own* local matrix. Real protocols already make decisions with that knowledge.
- **Novelty is narrow but real.** No published work was found that trains a model on vector or matrix clocks. But latency forecasting, predicting an action's effect (Sinan, ASPLOS'21) and predicting on unseen hardware all have strong prior work.
- **Caveat:** the shared web-search allowance ran out partway through. The "nobody has done this" claim wasn't re-checked, and some 2026 work may be missing.

## 1. The clocks that matter

| Clock | Real problem it causes | Role in the experiment | Can your M1 mimic it? |
|---|---|---|---|
| Logical (Lamport, vector, matrix, hybrid) | Stale knowledge blocks log cleanup and convergence | Features | Yes, in your own service |
| Wall clock and its sync: ntpd ~10 ms error, chrony ~100 µs, AWS PTP <40 µs, PTP ~0.1 µs | CockroachDB retried 99.3% of reads at 1 ms clock uncertainty vs 0.08% at 100 ns. Its nodes shut down past 80% of the max offset | Fault, feature, and a source of label error | Partly; real sync behaviour needs several machines |
| Oscillator drift (5–30 ppm between servers, driven by temperature) | Error grows between syncs | Fault | Yes, simulated |
| CPU clock speed (frequency scaling, turbo, idle states, throttling) | CPUs stuck at 50% speed went unnoticed for weeks to months (FAST'18). Idle-state wake-ups of 33–290 µs make lightly loaded servers slower at the tail | Fault, feature, confound | No frequency control on Apple Silicon; approximate it |
| GPU clocks (thermal and power throttling) | One straggler GPU slows thousands (Llama 3). GPUs of the same model differ ~8% | Fault, feature | No; needs cloud GPUs |
| OS clock sources, VM pauses and migration | Clock steps have caused outages. VM pauses last up to 30 s, with frequency jumps of up to ~100 ppm | Fault, confound | Pauses yes; the rest partly |

Keep three clocks separate:
- **True time** (the host or harness clock) is used only for labels.
- **Each node's perceived time** carries the injected skew and drift.
- **Logical time** is used for features.

## 2. What matrix clocks actually carry

- **Two kinds of lag in one matrix.** M_i[j][k] holds two kinds of lag:
  - first-order: how far j trails k, which is what operators call replication lag;
  - second-order: how stale i's belief about j is, which is the proposal's D.

  The lag a leader reports is the sum of the two. Using it as the label leaks D into the answer.
- **Key result: the N³ tensor is redundant offline.** Every copy of row j, wherever it's held, is an older snapshot of j's own vector clock. With complete logs, D can be computed exactly from the N vector-clock histories, so a central model gains nothing from the full tensor, and H3 ("every server's matrix beats one") is close to guaranteed. This is the research agents' derivation, confirmed in a small simulation, and I checked the reasoning against the update rules. It is not a published result.
- **Where the matrix does add information:** inside node i, M_i knows things its vector clock can't. Real protocols use that knowledge to decide when an update has reached everyone: log cleanup, CRDT causal stability, and Flink watermarks (a minimum over all inputs' progress). That makes "can node i forecast lag from its own matrix?" the question only matrix clocks can answer.
- **Make D usable:**
  - Raw counter gaps scale with traffic; Kafka dropped count-based lag for exactly this reason (KIP-16). Convert gaps to seconds on the origin node's own clock, as PostgreSQL does.
  - Keep first-order and second-order lag as separate channels.
  - Add heartbeats, because a silent node looks identical to a slow one.
- **Real systems expose only parts of the matrix:**
  - etcd, Kafka and PostgreSQL expose only the leader's row, and Raft resets it at every election.
  - Polling every MongoDB member gives an N×N table in seconds, with a ~2 s heartbeat floor.
  - Full matrices exist natively only in multi-origin systems such as CRDT stores.

## 3. Real problems it applies to, ranked

1. **etcd/Raft coordination** (it stores the Kubernetes control plane's state). This is the most feasible on a laptop.
   - In the NSDI'25 slow-fault study, one slow follower degraded etcd by up to 68%, 1.5× the damage of a slow leader.
   - With a 10 ms delay, adding CPU made the relative damage worse: 7%, then 26%, then 72% at 1, 2 and 5 cores.
   - Weak spot: only the leader's row exists.
2. **Stragglers in large ML training.** This is where industry hurts most.
   - At ByteDance (OSDI'25), 42.5% of jobs straggle and 10.4% of GPU-hours are wasted.
   - At Alibaba (ATC'25), slow-but-working hardware delays large jobs 1.34× on average.
   - Weak spots: the field is crowded, and the reviewer reasons that synchronous training equalizes every rank's logical clock at each step. Logical signal then mostly exists in pipeline or asynchronous training.
3. **Decentralized knowledge lag** (gossip membership, CRDT stores). The matrix is essential only here. The industry anchor is narrower: Consul/Serf, Cassandra, Akka, local-first apps.
4. **Databases that wait on clock uncertainty** (CockroachDB, Spanner). Here physical clocks cause lag directly, and changes to the time infrastructure become the actions. Weak spot: per-node clock skew is hard to inject on a Mac.

Finance, telecom and power grids have serious clock problems, but those are about precise physical time and need PTP or GPS hardware. They fit poorly.

## 4. Mimicking real failures locally

Your M1 Pro supports four tiers:
- **T0, deterministic simulation:** Rust in virtual time. Labels are exact and runs are fast and forkable. But FoundationDB warns that simulation "is not able to reliably detect performance issues", so lag sizes must be re-measured on real runs.
- **T1, native macOS processes:** real scheduling. Pinning a node to the efficiency cores acts as a slow-node fault, but it also throttles disk and network I/O, so label it that way.
- **T2, Linux containers in Docker's VM:** network faults work (the kernel includes the netem module). CPU quotas also work, but they produce stalls, not a slower clock.
- **T3, real Linux in the cloud or on a testbed:** CPU frequency caps, real clock sync, real hardware variety. CloudLab, Chameleon and FABRIC all require a faculty PI.

The proposal's crashes, delays and partitions miss most real causes of lag. Inject these:

| Failure | Evidence it matters | How to inject |
|---|---|---|
| Operator actions: config push, rolling restart, leader transfer, membership change, snapshot, defrag | Upgrades and config changes are the largest known outage cause | Scripted |
| A node that is slow but alive (CPU, disk, NIC) | 101 production incidents; 17% took months to diagnose | CPU quotas, FUSE disk delay, network rate limits |
| Partial partitions | 28.7% of partition-caused failures | Per-link firewall and netem rules |
| Self-sustaining overload ("metastable") | At least 4 of 15 major AWS outages, lasting 1.5–73.5 h | Clients that retry, 50–95% load, plus a short trigger |
| GC and process pauses | Stall the coordinators and quorums that wait on the paused node | SIGSTOP, forced GC |
| Clock skew, drift, steps | Cause waits, retries and node shutdowns | Fake time inside your own service; VMs or real machines otherwise |

For the protocol, reuse the NSDI'25 study's grid, which has public tooling (github.com/OrderLab/xinda):
- packet loss 1–70%, network delay 100 µs–1 s, disk delay 1 ms–1 s;
- one faulty node per run, a 30 s warm-up, repeated runs.

Choose actions at random and log the probability of each choice. Run identical repeats to measure the noise floor, and discard runs where the laptop's CPU saturates. The reviewer estimates about 30 runs per hour.

## 5. What to log from each process

- **Events** (send, receive, local, action, fault): node, peer, message id, vector clock, hybrid clock, raw monotonic time, true time, and the id of the action that caused it.
- **Metrics, about once a second:**
  - CPU, memory and I/O pressure (Linux PSI), run-queue wait, CPU throttling, CPU time taken by the hypervisor ("steal"), real CPU frequency;
  - GC pauses, queue depths, per-link round-trip time and retransmits.

  Queue depth predicted problems better than CPU or latency did in Seer (ASPLOS'19).
- **Clock health** (multi-machine runs): offset, error bound, sync status.
- **Actions and faults:** type, parameters, target, start, end, and selection probability.
- **Labels:**
  - per-event lag in true seconds;
  - per-node p99 latency timed from each request's intended send time, which keeps stalls in the measurement;
  - onset, peak, time to recover, and whether the lag outlasted its trigger.

  Only about 16% of 9,152 injected faults had user-visible impact in one study, so record impact explicitly.
- **Overhead:** send only vector clocks with messages (64–128 bytes). A full 16×16 matrix is 1–2 KB, and about 1 KB of piggybacked metadata cost Pivot Tracing up to 15.9% extra latency. Rebuild matrices and D offline, and include runs with instrumentation off as controls.

## 6. ML models to build

**Baselines reviewers will demand.** Simple models often win here: a one-layer linear model beat Transformer forecasters on all 9 standard datasets. The list:
- carrying the last value forward;
- windowed linear models;
- gradient-boosted trees;
- the phi accrual detector;
- simulation of staleness from message delays (PBS);
- gossip staleness models (Age of Information);
- comparing each node against its peers (Minder, IASO);
- Sinan's design;
- zero-shot time-series foundation models (Chronos, TimesFM).

**Main model.** An action-conditioned network over pairwise N×N staleness matrices plus per-node features.
- It uses layers that don't care how servers are numbered (15 parameters per layer, vs 203 for the full 3-D tensor) and a temporal encoder.
- It outputs uncertainty ranges at 1, 10 and 60 s, plus onset, peak and recovery time.

**Comparators:**
- a temporal graph network that reads the raw message stream;
- a point-process model of heartbeat timing (a learned phi accrual);
- a survival model where each fault type is a competing risk.

**What-if predictions.** Because the actions are randomized, a plain action-conditioned model is enough. The extra "balancing" machinery didn't help even under confounding (ICML'24).

**Replace H1 and H3 with an ablation ladder,** run on the same model:
1. the action alone;
2. plus each node's own lag history;
3. plus per-link physical features;
4. plus first-order logical features;
5. plus the matrix.

Credit the matrix only where a step beats the one before it, with confidence intervals.

**Evaluation:**
- Split the data by whole runs, and hold out entire fault and action types.
- Use at least 5 seeds with confidence intervals and proper statistical tests.
- Score what-if rankings with rank correlation and regret.
- Add a closed-loop test: a scheduler delays actions based on the forecasts, scored by SLO violations.

## 7. What must change in the proposal

| Issue | Severity | Fix |
|---|---|---|
| "Lag" is undefined, and the obvious labels are computed from the inputs | Fatal | Label = lag in true seconds, measured independently of the features |
| The N³ tensor is redundant offline, H3 is near-guaranteed, and H1's baselines are weak | Fatal | The ablation ladder, plus new hypotheses about decentralized prediction |
| D isn't zero when the system is healthy, it scales with traffic, and it can't tell idle from slow | Major | Measure in seconds; separate the two kinds of lag; add heartbeats |
| H4 (unseen hardware) can't be tested on a laptop; HELP needed at least 10 device types | Major | Drop it, or reframe it as unseen *slowdown profiles* |
| H2 only shows the model learned the simulator | Major | Replay each action from a frozen state with 5+ seeds, add paired runs on the real system, and report the gap between the two |
| References [7] and [10] are mis-described | Major | [7] (PREVENT) uses system metrics, not tracing. [10]'s real title is "Method for automatically retrieving workflow and method for detecting intrusion in distributed system" (Siemens). It diffs an N×N vector-clock table, so it is closer to your idea than the proposal admits |

All 10 references exist, including [6] (STLGT, arXiv, April 2026).

## 8. Candidate directions

1. **Forecast etcd lag under slow faults and operator actions.** This is the low-risk first paper. It builds the harness, labels, noise floor and baselines that everything else reuses.
2. **Decentralized matrix-clock forecasting**, with 8–32 gossip- or CRDT-style nodes, first in Rust simulation and then as native processes. This is the genuinely novel core.
3. **Rank straggler fixes in ML training** from each rank's logical progress, using ByteDance's open-source what-if replayer as the baseline.
4. **Clock-uncertainty-aware lag** in CockroachDB-style databases.

I recommend 1, then 2: direction 1 makes direction 2 credible, and 2 is the result only matrix clocks can deliver.

## Still open (from the skipped gap-fill round)

1. Measure what your M1 can actually run: cluster capacity, noise floor, and which clock-fault methods work. That's hands-on testing, not web research.
2. Pick a runnable system where nodes really hold matrix knowledge.
3. Finish the novelty search.
4. Write recipes for change-induced and self-sustaining overload failures.
5. Find out whether ML-training stragglers reproduce at laptop scale.
6. Price real hardware variety without a faculty testbed.

The fact-checked source list is in [sources.md](sources.md).
