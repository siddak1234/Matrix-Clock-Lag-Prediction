# Plan: does clock data warn before a fault is felt?

Approved by the author on 9 Dec 2026. Copied on 9 Dec 2026 from the "Final plan" tab of the author's planning doc, with sources added at the end. This file is the plan. Everything else, including [research/](../research/) and the planning doc's background tab (the decision record and later studies), is background; where they differ, this plan wins.

Working checklist: [phases.md](phases.md). Pass rule: [pass-rule.md](pass-rule.md).

## Goal

Use clock data together with logs to predict each server's near-future load, and warn before a fault is felt.

## The question

Does a member's clock gap start to move before clients feel anything, early enough for a small model to warn 10 s ahead and beat a simple threshold? The clock gap is how far a member's applied log index trails the newest committed index in the cluster.

## What counts as a pass

The rule decided on 8 Dec 2026, unchanged. On held-out fault runs, the best model warns at least 10 s before impact for at least half of the impact episodes, raises at most 1 false alarm per fault-free hour, and beats the best simple baseline on both. A random-score baseline must fail.

- **Impact:** 1.44% or more of client requests over the latency target in a 10 s window. The target is the fault-free 99.9th percentile, or the 99th if that proves unstable.
- **Warning:** an alert that starts after the fault begins and at least 10 s before impact. An alert in fault-free time is a false alarm.
- **Simple baselines:** a threshold on client latency, and a threshold on the machine reading the fault touches.

## Setup we have

- **Machine:** an Apple M1 Pro with 8 cores and 16 GB, Docker Desktop with its VM at the 8 GB default, and Python 3.13. Only Python packages are added: no Go and no Kubernetes tools.
- **Cluster:** etcd 3.6 at a pinned version, 3 members, one container each.
- **Load:** a Python client that sends at a fixed rate whatever the responses, spread over the three members, logging each request's intended send time and latency. The rate is about half of what the fault-free cluster sustains, and at least 100 requests per second so that a 10 s window holds 1,000.
- **Logged every second for each member:** the clock gap, read from etcd's own applied and committed counters; client latency; etcd's log warnings; CPU use and throttling.
- **Colab:** not needed. The hours are etcd runs in real time, which a GPU does not shorten, and the model is small enough to train on the Mac. It comes in only if a later step fine-tunes a pretrained model.

## The fault

One member, chosen at random, slows down gradually.

- Network delay on that member's links, rising over 60 to 120 s, if netem can be set inside Docker's VM. Step 1 checks this in about 5 minutes. Networking leads the outage causes ranked in the background tab.
- Otherwise CPU slowdown: the member's CPU limit is lowered step by step with [Docker's update command](https://docs.docker.com/engine/reference/commandline/container_update/), which works on running containers.
- The fault starts at a random time 30 to 60 s into the run, so a model cannot learn the schedule. A run lasts about 3 minutes (expected, not measured).

## Steps

| Step | What runs | Time | Decision |
| --- | --- | --- | --- |
| 1. Setup | The harness: cluster, load client, collector, fault injector, and one script per run that writes run.json and the data tables. The netem check. One smoke run | No long runs | The clock gap and latency can both be read every second. If the counters cannot be read, try etcd's status call. If neither works, stop: the signal is not available from unmodified etcd, and that is the finding |
| 2. Lead check | 10 fault-free runs and 6 fault runs. Plots only, no model | About 1 hour | The clock gap leaves its fault-free band, the range seen in the 10 fault-free runs, at least 10 s before impact in most of the 6 runs. If not, slow the ramp once and repeat. If it still does not lead, stop and report that. This step also fixes the ramp's top severity and the latency target |
| 3. Main run | 90 fault runs, 60 to train and validate and 30 held out, fixed by run ID beforehand. 4.5 fault-free hours, 3 of them held out. The baselines and one small model, gradient-boosted trees, train on the Mac. The pass rule is scored once on the held-out runs. The model is then retrained on clock inputs only, logs only and machine readings only | One night, about 9 hours | Pass or fail against the rule. Either way the result and the data are written up |
| 4. Only if step 3 passes | One addition per night. The first is a second fault the model never trained on, CPU slowdown if the first was network delay | One night each | Chosen after step 3, from what it showed |

The runs come to about 10 hours (expected, at 3 minutes per run). Step 2 measures the real time per run. If step 3 would not fit in one night, training runs are cut first, never the 30 held-out runs or the 3 held-out fault-free hours.

## Practices kept, and why

- **Look before modelling.** If the clock gap does not move first, nothing downstream matters, and step 2 finds that out in an hour.
- **Three members.** 98% of 198 sampled failures showed on three nodes or fewer (Yuan et al., OSDI'14).
- **Ten fault-free repeats.** Fewer cannot support an interval on the noise (the CONFIRM method of the OSDI'18 variability study, as reported by a later study).
- **30 held-out fault runs.** They detect a gap of roughly 40 points between model and baseline at 80% power (our derivation). A smaller edge is not this project's concern, and the result is reported with its interval.
- **3 held-out fault-free hours.** By the rule of three, no alarms in 3 hours bounds the rate at 1 per hour with 95% confidence.
- **Splits by whole run**, thresholds chosen on validation runs only, held-out runs scored once, and the pass rule committed to the repository before step 3.
- **Records:** a run.json for every run and a dated lab-notebook entry for every session.

## Not in this plan

These stay in the background tab and come back only if step 3 passes: 5-member clusters, a Kubernetes-shaped workload, the NSDI'25 fault grid, more faults and shapes, long runs for the stock alert, a fresh test set, pretrained models, the matrix-clock study on a purpose-built service, and unseen hardware.

## Unknown until measured

Three things cannot be settled on paper, and each has its consequence written above: whether netem works in Docker's VM, which decides the fault; whether the clock gap can be read from stock etcd every second, which step 1 tests; and the real time per run, which step 2 measures.

## Sources

Carried over from the background tab's source list. "Our derivation" figures have no external source.

- [Yuan et al., Simple Testing Can Prevent Most Critical Failures](https://www.eecg.utoronto.ca/~stumm/Papers/Yuan-Login15.pdf) (OSDI'14; the ;login: 2015 version is linked): 98% of 198 sampled failures showed on three nodes or fewer.
- [Maricq et al., Taming Performance Variability, OSDI'18](https://www.usenix.org/conference/osdi18/presentation/maricq): the CONFIRM method. The 10-run minimum is as reported by [a later study](https://arxiv.org/pdf/2410.11554).
- [Rule of three](https://en.wikipedia.org/wiki/Rule_of_three_(statistics)): no events in n trials gives a 95% upper bound of 3/n.
- [Google SRE workbook, Alerting on SLOs](https://sre.google/workbook/alerting-on-slos/): the 14.4 burn-rate paging threshold. At a 99.9% objective that is 14.4 × 0.1% = 1.44% of requests; applying it to 10 s windows is the background's adaptation.
- [Docker, container update](https://docs.docker.com/engine/reference/commandline/container_update/): changes CPU limits on running containers.
- [etcd metrics reference](https://etcd.io/docs/v3.5/metrics/etcd-metrics-latest/): the applied and committed proposal counters, listed for 3.5 and still to be confirmed on 3.6.
- [Uptime Institute, Annual outage analysis 2026](https://datacenter.uptimeinstitute.com/rs/711-RIA-145/images/2026.AnnualOutageAnalysis.pdf): networking is the most frequent cause of IT service outages (about 23%, read from a chart).
