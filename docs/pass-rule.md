# Pass rule

**Status: draft.** The rule was decided on 8 Dec 2026 and does not change. The blanks are filled in Phases 1 and 2. The whole file is then frozen in one commit before Phase 3 (step 3 of [plan.md](plan.md)), and nothing in it changes after that commit.

## The rule

On held-out fault runs, the best model:

- warns at least 10 s before impact for at least half of the impact episodes;
- raises at most 1 false alarm per fault-free hour;
- beats the best simple baseline on both.

A random-score baseline must fail.

## Definitions (from the plan)

| Term | Definition | Value |
| --- | --- | --- |
| Impact | 1.44% or more of client requests over the latency target in a 10 s window | |
| Latency target | The fault-free 99.9th percentile, or the 99th if that proves unstable | ___ ms at the ___ percentile (Phase 2) |
| Warning | An alert that starts after the fault begins and at least 10 s before impact | |
| False alarm | An alert in fault-free time | |
| Simple baselines | A threshold on client latency, and a threshold on the machine reading the fault touches | Reading: ping round-trip time to each member, once a second (Phase 1) |
| Random-score baseline | Random scores passed through the same alert rule | |
| Model | One small model, gradient-boosted trees | |

## Data (from the plan)

- **Fault:** network delay (netem) on all of one member's traffic, in both directions (Phase 1, D6). Severity is the one-way delay per side in whole ms. The member is chosen at random. The fault starts 30 to 60 s into the run and rises over 60 to 120 s (unless Phase 2 slows the ramp) to ___ ms (set in Phase 2).
- **Fault runs:** 90 in total, 60 to train and validate and 30 held out.
- **Fault-free time:** 4.5 hours, 3 of them held out.
- **Assignment:** by run ID before the night. Schedule file ___, seed ___.
- **Scoring:** thresholds are chosen on validation runs only, and held-out runs are scored once.

## To settle before the freeze

The plan leaves these open, and each needs one written answer. (bg) marks a suggestion from the planning doc's background tab.

1. **Impact line if the 99th percentile is used.**
   - 1.44% is 14.4 times the 0.1% allowed at 99.9%. At the 99th percentile the same multiple is 14.4% (bg).
   - Keeping 1.44% would fail: it would be crossed by chance in about 8% of fault-free windows (our derivation).
2. **What counts as fault-free time:** fault-free runs only, or also the part of each fault run before the fault starts (bg: both).
3. **Alerts that are neither a warning nor a false alarm:**
   - alerts that start less than 10 s before impact (bg: detection only);
   - alerts in fault runs that never reach impact (bg: reported separately, counted on neither side).
4. **The false-alarm test.** Either:
   - the observed rate is at most 1 per hour, so up to 3 alarms in 3 hours; or
   - the 95% upper bound is at most 1 per hour, which needs no alarms in 3 hours (rule of three).
5. **"Beats the best simple baseline on both"** when both have zero false alarms. (bg: warns in more episodes, the paired-bootstrap 95% interval of the difference excludes zero, and its false alarms are no higher.)
6. **Inputs:**
   - the feature columns of each input group (clock, logs, machine readings), used by the ablation retrains;
   - whether client-latency history is a model input.
7. **Model target:** the training label and its horizon.
8. **Alert rule:** the threshold, hold time and reset time for the model and for each baseline, all chosen on validation runs.
9. **Splits:**
   - the train/validation split of the 60 fault runs;
   - the split of the 1.5 non-held-out fault-free hours.
10. **Failed runs:** for example, a harness error reruns the same assignment. No held-out run is dropped because of its result.
11. **Scoring:** the script's path and the commit that is scored.

## Freeze

- Frozen in commit ___ on ___.
- Held-out runs scored on ___. Result: ___.
