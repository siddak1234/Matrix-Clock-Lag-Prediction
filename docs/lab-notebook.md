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
