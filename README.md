# Matrix Clock Lag Prediction

Does a cluster's own clock data warn of a fault before users feel it?

This repository began as the proposal *Learning from Logical Time*, which forecast server lag from matrix clocks (PDF below). A fact-checked research review and a decision record narrowed it. On 9 Dec 2026 the author approved a first study on a real replicated database, etcd.

The study asks whether a member's **clock gap** moves before clients feel a fault. The clock gap is how far the member's applied log index trails the newest committed index. The gap has to move early enough for a small model to warn 10 s ahead and beat a simple threshold.

## Status (9 Dec 2026)

The plan is approved and the pass rule is decided. Nothing has been built or measured yet. Next: Phase 1 in [docs/phases.md](docs/phases.md).

## Files

| Path | What it is |
| --- | --- |
| [docs/plan.md](docs/plan.md) | The approved plan. Where anything else differs, it wins |
| [docs/phases.md](docs/phases.md) | The plan as a phased checklist: the working to-do list |
| [docs/pass-rule.md](docs/pass-rule.md) | The pass rule and its definitions. A draft until it is frozen and committed before the main run |
| [docs/lab-notebook.md](docs/lab-notebook.md) | One dated entry per session |
| [research/synthesis.md](research/synthesis.md) | Research review of the original proposal (8 Dec 2026). Background |
| [research/sources.md](research/sources.md) | Every research finding with its fact-check verdict and sources |
| [Matrix Clock Lag Prediction Proposal.pdf](Matrix%20Clock%20Lag%20Prediction%20Proposal.pdf) | The original proposal |

## Setup

- One laptop: Apple M1 Pro, 8 cores, 16 GB.
- Docker Desktop, running a 3-member etcd 3.6 cluster.
- Python 3.13.
- No GPU or cloud.

## Parked

These come back only if the main run passes:

- the matrix-clock study, on a purpose-built service;
- larger clusters;
- more faults;
- unseen hardware.

The decision record and these later studies are kept in the author's planning doc.
