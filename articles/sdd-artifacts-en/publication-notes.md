# Publication notes — AI Field Notes / 05 (EN)

## Status
Draft. Publishing, figure production, and blog/Medium sharing are **subject to Ayhan's approval**.

## Title alternatives
- Does Writing a Plan First Make AI Agents Better? SDD, Artifacts and TDD (selected)
- SDD Across 120 Runs: Where It Helped, Where It Did Not
- Why "Write a Spec First" Is Not Enough for AI Agents

## Medium tags
Artificial Intelligence, Software Engineering, AI Agents, Claude Code, Codex, Test Driven Development

## LinkedIn draft
We ran 120 agent sessions asking them to write spec/plan/tasks first. The only clear gain was in a two-session handoff task: Sonnet went from 1/4 to 3/4. No gain in single-session work. Hybrid (Opus plans, Sonnet codes) produced the same product at 4.7× the cost. And our first "order violation" finding turned out to be a measurement bug — fixed and documented.

Research: https://github.com/ayhanblt/sdd-artifacts-planning-eval

## Source and number discipline
- Every number matches `NIHAI_SONUCLAR.md` and `RAPOR.md`; no new calculations.
- R0 compliance is described as N/A, never used as a success count.
- The "breaking the order produced better results" claim is explicitly refuted.
- No "Opus does better with a spec" claim: Opus has no R1/R2 runs in T1/T2.
- No p-values; findings are labelled exploratory.

## Pre-publication checklist
- [ ] Cover/figures (this draft has no images; the `figures/` layout in Chapter 04 can be reused as a template)
- [ ] Re-check every chart value against `artifacts/reports/main-v1_analysis.json`
- [ ] Keep the `pass^4 = 0` and binary-scale caveats
- [ ] Keep the Sol second-channel gap and harness≠model notes
- [ ] Ayhan's approval before publishing

## Data access and privacy
- Run records (capture, transcripts) are not published in the repo; the article cites only `RAPOR.md` and `artifacts/main-v1/NIHAI_SONUCLAR.md` as sources.
- Privacy scan: user paths (`/Users/...`) in 120 manifests: **0**; auth/key traces: **0** (Katip Ali's scan; re-checked this round).
- Jev packages are produced under the blinding rules and contain no condition/model identity. Raw Jev packages and run traces are not published.
