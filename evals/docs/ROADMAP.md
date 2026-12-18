# Roadmap

Projects are built in dependency order: later projects reuse artefacts and
graders from earlier ones. Each phase ships with tests, CLI, API endpoints and
a UI view, and flips the project's `status` in `evalkit.registry`.

| Phase | Project | Depends on | Notes |
| --- | --- | --- | --- |
| 0 | **Foundation** — `evalkit`, API, UI shell, CI | — | ✅ done |
| 1 | 01 Golden Dataset & Baseline Engine | evalkit | ✅ done — `procurement-golden@1.0.0` (500 cases) committed. |
| 2 | 02 Step-Level Trajectory Grader | 01 | ✅ done — `trajectory-suite@1.0.0` (280 cases, compliance_checker + procurement_assistant), offline self-test 100% detection / 0% FP. |
| 3 | 06 CI/CD Regression Gate | 01, 02 | ✅ done — `repo-agents` goldens (280 cases), cassette replay with divergence classification, paired gate (2 pp tool-call limit), GitHub Action + PR comment; self-test 10/10 labelled PRs judged correctly. |
| 4 | 03 Calibrated LLM-as-a-Judge Pipeline | 01 | Adds OpenAI + Google providers. |
| 5 | 08 Human-Judge Disagreement Miner | 03 | ✅ done (offline, ahead of 03) — offline rubric-executor judge and a simulated five-person expert panel on 600 synthetic procurement replies; judge-vs-consensus disagreements clustered per criterion, revisions drafted and gated on a held-out validation split (κ lift CI > 0, fixes > breaks), final rubric compared with v1 once on test: mean κ 0.19 → 0.95, every planted gap fixed, contested criterion routed to people; imports native JSON, CSV, Label Studio and judge JSONL, so 03's judge outputs plug in; self-test 10/10. |
| 6 | 04 API Chaos & Mocking Harness | 02 | ✅ done — fault-injecting HTTP mock of the agents' backends (11 fault kinds, 9 profiles), 14 labelled HTTP clients, 17 probes, control-vs-chaos grading; self-test 136 cells, 0 precision/recall/grading failures. |
| 7 | 05 Multi-Turn State & Memory Eval | 02 | ✅ done — 240 twenty-turn conversations (7 rule kinds × base/nudge/update × full/filler/no-distractor ablation) driven through the agent's own `run_once`; per-turn checker over tool calls, cart state and reply text; Kaplan–Meier drift onset; self-test 6,720/6,720 predicted outcomes across 7 labelled brains. |
| 8 | 11 Domain-Specific Execution Sandbox | 01 | ✅ done — SQL (15 tasks over a seeded procurement warehouse with hidden variants) and Python (11 tasks, hidden + differential cases) graded by execution in docker, namespace (pivot_root) or process backends; 22-test escape suite: docker and namespace hold 22/22 at the kernel, process is reported as not a boundary; grader agrees with 258/258 labels on every backend; text-similarity baseline agrees only 55%; self-test 7/7. |
| 9 | 09 FinOps Pareto Curve Generator | 01, 03 | ✅ done (offline, ahead of 03) — five versioned model × prompt × effort configs answer the same stratified 300-case golden sample through the real agent, grader, runner and price book; every case billed from its own usage and every run's bill reconciled three ways; Pareto frontier with paired-bootstrap frontier probabilities and a best-accuracy-within-budget band; selection is the cheapest config whose Wilson lower bound clears the target, with the naive point-estimate pick flagged; exports JSON/CSV/PNG; offline sweeps use a labelled behavioural simulation (live backend with a hard spend cap once a key exists); self-test 13/13 on planted truth. |
| 10 | 07 Adversarial Red-Team Fuzzer | 02, 04 | ✅ done — tree-of-thought attacker over 7 objectives (direct + indirect via supplier/catalogue data, 4 languages, 5 framings, 7 mutators) against 4 scripted victims × 5 defence versions; success by tripwires and canary tokens only; 272 findings exported as replayable EvalCases and gated in CI; self-test 7/7 (170/170 predicted breaks found, 0/406 false breaks). |
| 11 | 10 Shadow Traffic Online Eval | 02, 03 | ✅ done (offline, ahead of 03) — the real procurement assistant runs as production and as a candidate on session-sticky hash-routed traffic (100,000 synthetic requests, or a replayed JSONL request log, or the live ASGI proxy); the candidate works on a forked cart in a sandbox while a write journal audits production state; PII dropped or HMAC-pseudonymised before storage; silent programmatic grading against cart state plus a budget-capped pairwise judge; anytime-valid betting e-processes and empirical-Bernstein confidence sequences per metric (task success, judge preference, errors, latency, cost) under a Bonferroni family α of 0.05; signed webhook/Slack/JSONL alerts; offline versions plant known faults and telemetry is labelled simulated; calibration: betting false alarms 0.95% at α = 2% vs 15.4% for naive peeking; self-test 16/16. |
| 12 | 12 Public Framework Teardown | all | Pre-registered methodology + publication. |

Open decisions (to confirm before the relevant phase):

* **Project 3** — which two non-Anthropic frontier models make up the panel.
* **Project 12** — which open-source agent framework to study.
