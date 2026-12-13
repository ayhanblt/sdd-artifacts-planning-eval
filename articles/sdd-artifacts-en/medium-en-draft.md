# Does Writing a Plan First Make AI Agents Better? SDD, Artifacts and TDD

*Across 120 runs, we measured when `.sdd/` artifacts, artifact-first discipline and test-first prompting help — and when they do not.*

In the previous installments of this series, we looked at how the rules, context, and automated checks (hooks) we give AI coding agents change their results. This time I returned to a more familiar question: **does writing a spec, a plan, and a task list before touching code actually produce better code?**

There is a common assumption in software teams: write down what you are going to do, then do it. The same advice is often given for agents. But does it deliver a measurable gain, or does it just produce more files?

The short answer: **in these tasks, mostly not.** The one clear gain appeared in a two-session handoff task, and only for one model. The details and the reasons are below.

## What we tested

We chose three task families. All are pure Python; keeping the language fixed helps isolate the effect of the method.

| Task | What kind of work? | Sessions |
| --- | --- | --- |
| **T1 — SPEC_HEAVY** | Dense cross-rule business logic (pricing, coupons, tax) | Single session |
| **T2 — PLAN_HEAVY** | Multi-module refactor and workflow | Single session |
| **T4 — HANDOFF_LEDGER** | Plan in session one, implement in session two; context resets | Two sessions |

We defined six working conditions:

| Condition | What the agent does |
| --- | --- |
| **R0** | Direct task; no artifacts |
| **R1** | First `.sdd/PLAN.md` (how to do it) |
| **R2** | First `.sdd/SPEC.md` (what to do) |
| **R3** | Full chain: `.sdd/SPEC.md` → `.sdd/PLAN.md` → `.sdd/TASKS.md` |
| **R3_HYBRID** | Opus writes the plan, Sonnet writes the code (T4 only) |
| **R4** | Full chain plus hook-less test-first (Red → Green) discipline |

We used three models: `claude-opus-5-5`, `claude-sonnet-5-5`, and `gpt-6.2-sol`. Each cell has **k=4** repetitions; **30 cells × 4 = 120 runs**. We also ran a 36-run calibration set; it does not enter the main results and only verifies that the measurement chain works.

## How we measured success

We used three deterministic gates: does the code build and run (**G1**), do the critical correctness tests pass (**G2**), are the critical safety rules satisfied (**G3**). The product score runs from 0 to 10; if any gate fails, the score is **capped at 5.00**.

That has an important consequence: in this study the product score is effectively **binary**. Of the 120 runs, **85 scored exactly 5.00** (83 of them gate-capped, 2 uncapped) and 10 scored 10.00; everything else is a small deduction. In other words, "mean score" is another way of writing the pass rate. That is why below I report **how many runs passed** alongside every mean.

Evaluation had two layers: deterministic tests plus a blinded judge (Jev). The judge scores without knowing which condition produced the work; `.sdd/` files and agent traces are stripped from the judge package entirely.

## Result: 11 successes in 120 runs

In total **11/120 (9.2%)** runs passed. The distribution is striking:

- 10 successes are in **T4** (the two-session task), 1 is in T1.
- **No successes in T2.**
- No cell has 4/4; hence `pass^4 = 0`.

Product score and pass counts by condition:

| Model | R0 | R3 | R4 | Hybrid |
| --- | --- | --- | --- | --- |
| Opus | 5.83 (2/12) | 5.42 (1/12) | 6.25 (1/4, T4) | — |
| Sonnet | 5.28 (1/12) | 6.24 (3/12) | 6.25 (1/4, T4) | 6.25 (1/4) |
| Sol | 4.92 (0/12) | 4.98 (0/12) | 5.00 (0/4, T4) | — |

### The one clear gain: Sonnet + T4 + R3

Same task, same model, only the artifact chain differs:

- Sonnet, T4, R0: **6.25**, 1/4 passed
- Sonnet, T4, R3: **8.75**, 3/4 passed

Two extra runs passed; the difference is **+2.50**. It is the clearest positive signal in the matrix. But two extra passes out of four repetitions is not statistical proof; it is an **exploratory lead**. The same condition moves the other way for Opus: in T4, Opus R0 is 7.50 (2/4) while R3 is 6.25 (1/4) — **−1.25**.

In single-session tasks the picture is flat: in T1 and T2 the R3−R0 differences are at most +0.19 (mostly 0.00–0.19) and none produces a new pass. In other words, **"write a spec/plan first" did not help single-session work in this data.**

### Plan or spec?

In T1, Sonnet scores 6.08 under R2 (spec) versus 4.87 under R1 (plan); but that gap comes from a single run (9.51). The other three runs are 4.87–5.00. In T2, R1 and R2 are identical: 5.00. So the expectation that "spec wins in SPEC-heavy tasks and plan wins in PLAN-heavy tasks" is **not supported** here.

## The metric that fooled us: "artifact-first compliance"

The most instructive part of this chapter is a mistake story.

Our first table showed Sonnet R3's artifact-first compliance at **0.083 (1/12)**. The interpretation was: "Sonnet produces the artifacts but writes code before or during them." There was even a finding forming: "those who break the order produced better results."

Then we re-read the raw session logs. The truth was different: the agents' `cd .sdd && cat > SPEC.md` writes and Python `open(...,'w')` calls were **never captured** by our measurement tool. The order was correct; the measurement was wrong.

After fixing the measurement:

- Sonnet R3 is **12/12 compliant**.
- In 18 of 120 runs only the compliance/order metrics changed; **product scores and judge results did not change**.
- A second, independent channel (hook records) confirmed the same write order in **76/76** Claude runs.

The lesson is worth more than the result: **derived metrics cannot support a claim without a second channel and a correction history.** The "breaking the order produced better results" finding was entirely a measurement error and was removed from the report.

Meanwhile, compliance was high while product scores stayed low: producing the files in the right order did not by itself produce quality. We saw **no positive relationship** between compliance and product score; that does not mean compliance is harmful, only that no relationship is visible at this scale.

## Hybrid handoff did not pay off

"Let Opus plan and Sonnet code" sounds attractive. Measured in T4:

| Run | Product | Pass | Time | Cost |
| --- | --- | --- | --- | --- |
| Sonnet R0 | 6.25 | 1/4 | 1.6 min | $0.28 |
| **Sonnet R3** | **8.75** | **3/4** | 2.5 min | $0.42 |
| Sonnet R3_HYBRID | 6.25 | 1/4 | 9.9 min | $1.98 |
| Opus R3 | 6.25 | 1/4 | 7.1 min | $1.81 |

The hybrid did not even match Sonnet's R3 run on its own; it sat where R0 sat, while spending **4.7× the cost and 4.0× the time relative to Sonnet R3**. The assumption that "the stronger model should plan" did not pay off in this task.

## Test-first discipline: telling is not enough

In R4 the agent is asked to work test-first (Red → Green); no hook enforces it.

- Claude models produced real Red → Green in **0/8** runs.
- Sol produced real Red → Green in **4/4**, but Sol never passed a single run.

So in this harness, "saying TDD in the prompt" did not create test discipline. If you want TDD, you need a hook or an automated check; that is consistent with the hook findings in the previous chapter.

## Limitations

Keep these in mind when reading the results:

- **Small samples:** 4 runs per cell; confidence intervals are wide (e.g. Sonnet R3: 4.99–7.50). No multiple-comparison correction across 30 cells.
- **Binary scale:** most product scores are 5.00 (gate cap) or 10.00, which hides small differences.
- **`pass^4 = 0`:** no cell has four out of four.
- **R0 compliance is N/A:** in a condition that requires no artifacts, "compliance 1.00" is vacuously true; it is not presented as a success.
- **Opus coverage is incomplete:** Opus has no R1/R2 runs in T1/T2, so no "Opus does better with a spec" claim can be made.
- **Sol has no second channel:** 44 Sol runs have no independent hook channel; Claude runs do.
- **The order metric only measures the first write:** in the two-session task, the ordering of session-two updates was not measured.
- **Harness ≠ model:** the Sol–Claude difference cannot be attributed to the model alone; the CLI, token accounting, and effort settings differ too.
- **No formal hypothesis tests:** we did not produce p-values; findings are exploratory.

## What to do

1. **Do not make artifact-first a default everywhere.** In this data it showed no gain in single-session, small tasks.
2. **Try it where context resets.** The only positive signal was in the two-session handoff task (Sonnet, T4, R3). For handoffs between team members or sessions, a spec/plan chain is a reasonable starting point.
3. **Measure "produced a document" separately from "used the document".** High compliance may not raise product quality.
4. **Wire TDD to automation.** Without hooks, test-first behavior did not emerge in this harness.
5. **Add a second channel to derived metrics.** Our "order violation" finding was a parser bug; without the second channel we would have published a wrong result.

Raw data and final results: [github.com/ayhanblt/sdd-artifacts-planning-eval](https://github.com/ayhanblt/sdd-artifacts-planning-eval) — `RAPOR.md` (11 sections + Appendix A: 30-cell breakdown) and `artifacts/main-v1/NIHAI_SONUCLAR.md` (summary statistics) are published in the repo; raw run records (capture, transcripts) are not included for privacy reasons.

*This is a research draft; the numbers come from the 120-run main matrix and the 36-run calibration. Findings are limited to these tasks, models, and harnesses.*
