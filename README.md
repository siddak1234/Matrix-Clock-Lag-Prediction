# Matrix Clock Lag Prediction

Does a cluster's own clock data warn of a fault before users feel it?

This repository began as the proposal *Learning from Logical Time*, which forecast server lag from matrix clocks (PDF below). A fact-checked research review and a decision record narrowed it. On 9 Dec 2026 the author approved a first study on a real replicated database, etcd.

The study asks whether a member's **clock gap** moves before clients feel a fault. The clock gap is how far the member's applied log index trails the newest committed index. The gap has to move early enough for a small model to warn 10 s ahead and beat a simple threshold.

## Status (9 Dec 2026)

Phase 1 is done: the harness is built and a smoke run worked end to end. Three Settings items are left for the author, listed in [docs/phases.md](docs/phases.md). Next: Phase 2, the lead check.

## Files

| Path | What it is |
| --- | --- |
| [docs/plan.md](docs/plan.md) | The approved plan. Where anything else differs, it wins |
| [docs/phases.md](docs/phases.md) | The plan as a phased checklist: the working to-do list |
| [docs/pass-rule.md](docs/pass-rule.md) | The pass rule and its definitions. A draft until it is frozen and committed before the main run |
| [docs/lab-notebook.md](docs/lab-notebook.md) | One dated entry per session |
| [docs/phase-1-sources.md](docs/phase-1-sources.md) | Facts the harness relies on, with sources and Phase 1 measurements |
| [harness/](harness/) | The test harness: cluster, load client, collector, fault injector, run script, checks, plot |
| [docker/tc/](docker/tc/) | Helper image with `tc` and `ping` (the etcd image has neither) |
| `data/` | Run data, git-ignored |
| [research/synthesis.md](research/synthesis.md) | Research review of the original proposal (8 Dec 2026). Background |
| [research/sources.md](research/sources.md) | Every research finding with its fact-check verdict and sources |
| [Matrix Clock Lag Prediction Proposal.pdf](Matrix%20Clock%20Lag%20Prediction%20Proposal.pdf) | The original proposal |

## Setup

- One laptop: Apple M1 Pro, 8 cores, 16 GB.
- Docker Desktop, running a 3-member etcd 3.6 cluster.
- Python 3.13.
- No GPU or cloud.

## Run it

One-time setup:

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
docker build -t mclp-tc:1 docker/tc
```

One run, then its plot (Docker Desktop must be running):

```
.venv/bin/python -m harness.run --kind smoke --fault netem --top 20 --rate 2000 --workers 4 --seed 1 --snapshot-count 1000000
.venv/bin/python -m harness.plot data/runs/<run_id>
```

Each run writes `run.json`, Parquet tables and logs to `data/runs/<run_id>/`. Runs other than test and smoke runs need AC power.

## Parked

These come back only if the main run passes:

- the matrix-clock study, on a purpose-built service;
- larger clusters;
- more faults;
- unseen hardware.

The decision record and these later studies are kept in the author's planning doc.
