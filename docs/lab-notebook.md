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

## 2026-12-10: Phase 2 batch A stopped, then redone (deviation)

- **Ran:**
  - The rate re-check with Kubernetes off, on a quieter host (`data/checks/rate-probe-k8s-off-2.json`). Every rate from 250 to 4,000 req/s held, with send-lag p99 at most 0.38 ms. 8,000 was limited by the client (send-lag p99 1.56 ms). The run rate stays 2,000 req/s.
  - Batch A, 01:47–03:19. A01–A03 were valid. A04 was invalid twice on client stalls: one 93 ms stall and a shorter one in the first run, and one 50 ms stall in the rerun. Each stall sent 100 or more requests over 10 ms late within 10 s. Two invalid runs in one slot stop the batch (P13), and the runner stopped at 03:19.
- **Deviation** (approved by the author, 10 Dec 2026):
  - The pins stop a batch but give no step to continue one.
  - The stopped batch moved to `data/archive/2026-12-10-phase2-batchA-stopped/`: its 5 runs, its log and the phase reference. It is kept and never analysed. Only send times were read from it, for the P13 check; no gap, latency or lead values.
  - Batch A was rerun from the start under a fresh reference. Code, schedule and run labels are unchanged. This is the remedy the Phase 2 prerequisites approve for a macOS update mid-phase.
  - The rerun started at 11:08, with the author working on the Mac. It stopped at 11:31 by P13: A01–A02 were valid, and A03 was invalid twice (client stalls of 120 ms and 106 ms).
- **Learned:**
  - **Likely cause: Apple Intelligence running overnight.** At both stall moments, its model services (`modelcatalogd`, `TGOnDeviceInferenceProviderService`) wrote 18,000–28,000 log lines in 35 s, and the kernel log showed Neural Engine models loading. In matching 35 s windows of clean runs A01 and A02 they wrote none. Photos analysis (`mediaanalysisd`, about 340% CPU) and Spotlight were busy during the clean runs too. This is a correlation over four windows, not proof.
  - The Mac was never quiet overnight. Before each of the 5 runs the runner waited its full 15 minutes, with load at 2.3–7.9. By 11:04 the model services were silent (4 log lines in 2 minutes).
  - **Correction to the entry above:** macOS automatic install stays on, by the author's later decision on 10 Dec. The rule is in [phases.md](phases.md) (Phase 2 prerequisites).
  - **Risk for Phase 3:** its run is planned overnight, when this work ran. Before the night, check whether it recurs. Whether Apple Intelligence is turned off is the author's decision; it stays on for now.
  - **Daytime use stalls the client too.**
    - Today's stalls hit all 4 client workers at once: the whole Mac paused, not one process. Both A03 runs started on a quiet Mac (load under 3).
    - 7 stall moments were matched to the system log, 2 from last night and 5 from today:
      - 3 coincided with Apple Intelligence model work (today's at 11:22:58, with push-notification activity);
      - 4 coincided with apps launching while the author worked. For example, `syspolicyd` was checking Comet's new helper processes at 11:28:09.
    - Free memory was 135 MB, with 4.2 GB of swap in use.
    - A 120 ms stall delayed about 290 requests in one second. The impact line is 288 over-target requests in a 10 s window, so one stall can fake an impact. P13 rejected these runs as designed.
  - Heavy Apple Intelligence model work appeared on 1 of the last 3 nights, sampled for one minute each hour from 00:20 to 06:20. On 10 Dec it logged 65,000–88,000 lines per minute at 03:20 and 05:20; on 8 and 9 Dec, at most 3,288.
- **Next:** pending the author's decision: a second redo of batch A, run only while the Mac is idle.

## 2026-12-16: Docker-free backend and a host probe; free Colab is too small (deviation, not yet in force)

- **Decided by the author:**
  - 11–12 Dec: runs move off the Mac, at no cost. Oracle's free tier was rejected.
  - 15 Dec: redesign the test bed so it needs no Docker and fits free hosted machines.
- **Built** (15 Dec; `MCLP_BACKEND=process`, Linux only):
  - etcd v3.6.17 runs as three plain processes from the official release archive, pinned by sha256.
  - The delay comes from `proxy/delayproxy.go`, a user-space proxy that needs no admin rights. It delays all of one member's traffic in both directions; severity keeps its meaning (one-way delay per side, whole ms). Peer traffic reaches it through each member's `HTTP_PROXY=socks5://…` setting, and client traffic through the member's front port.
  - The collector reads each member's gauges on its real client port, which the delay never touches. CPU use comes from `/proc`, with no throttling columns. The "ping" is an HTTP `GET /version` through the delayed path, not ICMP.
  - `harness/probe.py` measures a new host: timers, disk sync, delay calibration, three rate ladders under the Phase 1 rule, and one fault-free and one fault test run. Its summary shows health and timing only.
  - A four-angle code review ran before any hosted run, and its confirmed findings were fixed.
- **Deviation** (not yet approved for runs that count):
  - The process backend departs from D1 (Docker), D3 (the Mac as host), D6 (netem) and D8 (the tc image), and from the collector's ping and CPU readings. The CPU-limit fault is not available in it.
  - The pins in [phases.md](phases.md) are unchanged in this commit. Every change to them goes to the author for approval before any Phase 2 run on a new host.
  - The Docker backend behaves as before.
- **Ran:**
  - 15 Dec, dry run in an unprivileged 2-CPU Ubuntu container on the Mac: 2,000 req/s held with 1 client worker, both test runs were valid, and a 20 ms setting raised the delayed member's round trip from 0.5 to 41.4 ms.
  - 16 Dec, the probe on a free Google Colab CPU machine, driven from the Mac with Google's Colab CLI (`colab/make_cli.py`). Results: `data/platform-2026-12-16/colab-probe/`.
    - Machine: 2 CPUs that are one physical core (Xeon 2.2 GHz), 12.7 GiB, Ubuntu 24.04. Disk sync took 4.4 ms at the median. A 1 ms sleep overshot by 0.1 ms at the median, and no CPU time was stolen.
    - Delay calibration: settings of 1, 5, 10 and 20 ms added 2.4, 10.6, 20.7 and 40.7 ms to the round trip (expected 2, 10, 20, 40).
    - Rate ladders: the best setting held 50 req/s, so the run rate is 25. At 100 req/s every request succeeded, but send-lag p99 was 1.9–2.3 ms against the 1 ms limit.
    - Both 180 s test runs at 25 req/s were invalid on send-lag p99 (1.28 and 1.57 ms). All 4,500 requests succeeded in each, and all fault steps applied.
    - Three single steps outside the probe's rule (1 worker, 50 ms spin): at 250 req/s send-lag p99 was 77 ms; at 500 req/s latency p99 was 1.25 s; at 1,000 req/s 32% of requests succeeded.
- **Learned:**
  - The delay proxy works on a hosted machine without admin rights, and the pinned etcd archive hash matched there.
  - A free Colab CPU machine cannot carry the experiment. The client, three members, the proxy and the collector share one core. Its run rate of 25 req/s is below the plan's minimum of 100, and at that rate a 20 ms delay holds back about one entry.
  - The archive in `colab/make_notebook.py` carried a timestamp, so its fingerprint changed on every build. It is now byte-reproducible.
- **Next:** run the same probe on a GitHub-hosted runner with 4 CPUs (`.github/workflows/probe.yml`, on a push to a `probe/…` branch). Then bring the host, the request rate and each changed pin to the author.

## 2026-12-17: Host probe on GitHub-hosted runners; a start-up race fixed; the lead check questioned

- **Ran** (branch `probe/gha-host`, `.github/workflows/probe.yml`; results in `data/platform-2026-12-17/`; test runs only):
  - Probe 1 (commit `3cd868c`; AWS, Intel Xeon 6975P-C, 4 CPUs as 2 cores × 2 threads, 15 GiB).
    - Disk sync took 0.19 ms at the median. Settings of 1, 5, 10 and 20 ms added 2.1, 10.5, 20.5 and 40.4 ms to the round trip.
    - All three client settings held 2,000 req/s. At 4,000 every request succeeded and only send-lag p99 failed (1.37–1.42 ms). The run rate by the Phase 1 rule is 1,000 req/s, with 1 worker and a 2 ms spin.
    - Both 180 s test runs were valid: 180,000 of 180,000 requests, send-lag p99 0.07–0.09 ms.
  - Probe 2 (the same commit, re-run; Azure, AMD EPYC 9V74). Calibration matched within 0.4 ms and the first ladder held 2,000 req/s. A cluster start then failed with "delay proxy not answering".
  - Probe 3 (commit `b501660`; AWS, Intel Xeon 6975P-C). Same result as probe 1, and both test runs were valid.
- **Fixed** (`b501660`):
  - Teardown counted a killed process as gone once its main thread was a zombie. Its other threads could still hold the listening ports, so the next start could fail to bind. In the local container, ports were still held after 6 of 60 teardowns; after the fix, after 0 of 150.
  - Start now waits until every fixed port can be bound and records the wait. A proxy that exits at start is reported with its own log. Each run records the host's outgoing port range and the runner image.
- **Learned:**
  - GitHub's documentation (read 17 Dec 2026): a public repository's standard Linux runner has 4 CPUs and 16 GB at no charge, and a job may run 6 hours. Every job is a fresh machine on AWS or Azure, with no free way to choose the cloud or chip. Logs and artifacts last at most 90 days, and any signed-in user can read them.
  - The runner's outgoing port range is 32768–60999, so the harness's fixed ports lie outside it.
  - A five-reviewer check of the move is saved in `data/platform-2026-12-17/gha-plan-check.json`. Its main finding concerns the lead check, not the host:
    - The fault delays the member's client traffic too (D6), so writes through that member slow by about 4 times the delay as soon as the ramp starts.
    - In probe 1's fault-free test run, the 99.9th percentile of latency was 5.55 ms against a median of 0.87 ms. Impact is therefore expected near 2 ms of delay, 5–10 s after the fault begins.
    - The gap grows about 1 entry per ms of delay at 1,000 req/s, and the fault-free gap reached 8 entries in that run. It is expected to leave the band near 9 ms of delay, tens of seconds later.
    - So "no lead" is the expected result of Phase 2 as pinned. This rests on one fault-free test run, the calibration and the ramp arithmetic. No gap, latency or lead of any fault run was read.
  - The same check lists what a Phase 2 run on this host would need: a CPU pin and a schedule for 1,000 req/s; a rule for the baseline-before-faults order inside one job (P16) and for reruns; a rate-relative late-send count (P13); proxy-health checks in place of netem drops; and a baseline command that stops the job on a STOP decision.
- **Deviation:** none in force. No pin has changed.
- **Next:** the author decides whether to run Phase 2 as pinned on this host or to redesign the fault first. The changed pins follow that decision.
