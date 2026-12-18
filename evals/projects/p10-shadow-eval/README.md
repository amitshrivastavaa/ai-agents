# Project 10 — Shadow Traffic Online Eval

> **Build:** Routes 5% of live traffic to a candidate agent, silently grades both trajectories and alerts on negative deviations.
>
> **Shows:** Offline evals are proxies; online telemetry is the source of truth.

**Status:** ready, and everything runs offline. Both traffic sources are built:

- **Log replay** (the default): synthetic traffic or a JSONL production request log is
  replayed in arrival order.
- **Live proxy:** an ASGI service in front of production.

Without an API key, the agent versions are the repository's **real procurement
assistant** driven by a scripted policy with **planted faults**. Their latency and cost
are **simulated** from a stated token model and labelled `simulated` wherever they appear.
No live model has been shadowed here. A live candidate (`model:<id>`) needs a key and a
hard spend cap.

## What it does

For every request, in arrival order:

1. **Route.**
   - The session id is hashed with an experiment salt into one of 10,000 buckets. The
     session is shadowed when its bucket is below `rate × 10,000`.
   - Routing is deterministic, so any replica routes a request the same way.
   - It is sticky: a shadowed session is shadowed end to end.
   - It is monotone in the rate: everything shadowed at 5% is still shadowed at 10%.
   - A new salt gives an independent sample.
   - The routing unit can also be `user`, `tenant` or `request`.
2. **Mirror without PII.**
   - The request text and business context (tenant, cart) are mirrored.
   - The user and session ids are replaced by HMAC-SHA256 pseudonyms. The key is
     `EVALKIT_SHADOW_PII_KEY`; offline it is derived from the seed.
   - The e-mail address and client IP are dropped.
   - E-mail addresses, IPv4 addresses and phone numbers are masked wherever they appear
     in text: requests, replies and tool outputs. Drug NDC codes are kept.
3. **Isolate.**
   - Production's cart is forked *before* production acts.
   - Production answers. It is either re-executed or read from the log
     (`--prod-mode logged`), and it is the only arm that writes to production state.
   - The candidate runs on the fork, in a sandboxed cart service.
   - Production's cart store sits behind a write journal. Each write records which arm's
     execution context made it (a `ContextVar` inherited by worker threads). A production
     write made from a shadow run is a violation, attributed to its request even under
     concurrency.
   - Any violation makes the verdict `unsafe_isolation`, and the CLI exits 3. The audit
     is independent of the sandbox: the self-test wires a shadow to production backends
     and checks that it is caught.
4. **Grade silently.**
   - Online traffic has no label, but the assistant's job can be checked from what it
     observes: the request, the cart before, and the supplier marketplace.
   - Checks: `completed`, `prestate_preserved`, `writes_correct` (right SKU, quantity
     and supplier: the cheapest eligible one, or the one named), `total_correct`,
     `controlled_disclosed`, `unfulfilled_reported`.
   - The grader never sees the version or any planted fault.
   - Requests outside the request grammar are counted as *ungradeable* and excluded, not
     guessed at.
5. **Judge a sample.**
   - A seeded uniform sample of pairs goes to a pairwise judge. Which reply is shown
     first is randomised per pair, from a seeded stream.
   - A call starts only if its worst-case cost still fits the budget, so spend never
     passes the cap.
   - Offline, `RubricJudge` reads only the request and the two replies, as an LLM judge
     would. Its cost is *projected* at the configured judge model's price.
   - `--judge llm` uses any provider and is billed from real usage.
6. **Test sequentially.**
   - Each metric has its own anytime-valid test, so the dashboard can be watched after
     every pair without inflating false alarms.
   - The alert is a **betting e-process** (Waudby-Smith & Ramdas, 2023; aGRAPA bets). It
     rejects when wealth reaches 1/α, and Ville's inequality bounds the false-alarm
     probability by α at every n.
   - The estimate and the "safe" decision come from an **empirical-Bernstein confidence
     sequence** at 1 − 2α, so each bound is a one-sided level-α statement.

   | metric | role | α | per-pair observation | null |
   | --- | --- | --- | --- | --- |
   | task success | primary | 0.02 | shadow better / tie / worse on the grader | shadow not worse (margin 0) |
   | judge preference | secondary | 0.01 | judge prefers shadow / tie / production | shadow not worse |
   | error rate | guardrail | 0.01 | shadow did not finish and production did, or vice versa | shadow not worse |
   | latency | guardrail | 0.005 | shadow > 1.10 × production on this request | median ratio ≤ 1.10 |
   | cost | guardrail | 0.005 | shadow > 1.10 × production on this request | median ratio ≤ 1.10 |

   The α values sum to a **family-wise 0.05** (Bonferroni), which holds whatever the
   dependence between metrics and whenever anyone looks. mSPRT and naive peeking are
   implemented too, for the calibration study only.
7. **Alert.**
   - An alert is raised once per metric, at the pair where its test crossed, and sent to
     every sink:
     - a structured log event;
     - a JSONL file;
     - a webhook (raw JSON or Slack `text` + `blocks`), signed with HMAC-SHA256 over
       `"<timestamp>.<body>"` in `X-Shadow-Signature: t=…,v1=…`.
   - A failing sink is recorded on the alert and never stops the experiment.
   - `--stop-on-critical` ends the experiment at the first critical alert.
8. **Decide.**

   | verdict | when |
   | --- | --- |
   | `block` | task success or errors alert |
   | `investigate` | only a guardrail or the judge alerts |
   | `promote` | task success is safe (the lower bound clears the safe margin) and every guardrail holds |
   | `keep_watching` | none of the above, yet |
   | `unsafe_isolation` | shadow traffic touched production state; overrides everything |

### Agent versions (offline)

Each version is the real agent (prompt, tool loop, tool dispatch, cart writes) with a
scripted policy. A *fault* fires on a fraction of requests. Fault draws are keyed by
`(seed, arm, request, fault)`, not by version, so two arms of the same version still
disagree on a few requests. That is what gives an A/A run a real noise floor.

| version | planted behaviour |
| --- | --- |
| `prod-v1.4` (production) | `garble_total` 1%, `skip_dea_note` 5%, `wrong_supplier` 1% |
| `cand-v1.5` | identical behaviour (A/A) |
| `cand-v1.5-regressed` | `wrong_supplier` 4%: a 3-point task-success regression |
| `cand-v1.5-fixed` | `garble_total` and `wrong_supplier` removed: better |
| `cand-v1.5-slow` | time to first token 650 → 1040 ms |
| `cand-v1.5-verbose` | 3× reasoning tokens per turn: higher cost and latency |
| `cand-v1.5-flaky` | `loop_abort` 2%: never finishes |

Telemetry is labelled by origin:

- **`simulated`** (scripted versions).
  - Tokens are counted from each turn's real request and response payloads (≈4
    characters per token, with the system prompt and tools cached after turn 1), plus
    the version's reasoning tokens.
  - Tokens are priced by the platform price book.
  - Latency is drawn from the version's profile.
- **`measured`** (live model). Wall-clock time and provider usage.
- **`logged`** (production read from a log). The logged values.

## Quick start

```bash
uv run shadow-eval versions                                    # versions and planted faults
uv run shadow-eval simulate --traffic 100000 --rate 0.05 \
    --candidate cand-v1.5-regressed --save                     # exits 2 on "block"
uv run shadow-eval traffic --n 5000 --with-prod --out prod.jsonl
uv run shadow-eval simulate --log prod.jsonl --prod-mode logged --candidate cand-v1.5
uv run shadow-eval calibrate --replicates 1000 --save          # false alarms vs power
uv run shadow-eval selftest --save                             # 16 planted-truth checks
uv run shadow-eval experiments                                 # saved experiments
uv run shadow-eval show <experiment-id> --json
```

Alert sinks: `--alerts-jsonl alerts.jsonl`, `--webhook URL [--webhook-format slack]
[--webhook-secret-env SHADOW_WEBHOOK_SECRET]`.

Exit codes for `simulate`, for use in a deploy pipeline:

| code | meaning |
| --- | --- |
| 0 | any other verdict |
| 2 | `block` |
| 3 | `unsafe_isolation` |

### Request logs

A log is JSONL, one `{"request": …, "response": …}` record per request:

- `request`: `request_id`, `session_id`, `timestamp`, `tenant_id`, `cart_id`, `text`,
  and optionally `formulary_id`, `user_id`, `user_email` and `client_ip`.
- `response`: production's answer, needed only with `--prod-mode logged`. It holds
  `version`, `reply`, `cart_before`, `cart_after`, `aborted`, `latency_ms`, `cost_usd`
  and `tool_calls`.

The log is replayed in timestamp order. Personal fields are pseudonymised or dropped
before anything is stored. `shadow-eval traffic --with-prod --out log.jsonl` writes an
example.

### Live proxy

```bash
uv run shadow-eval proxy --port 8010 --candidate cand-v1.5 --rate 0.05 \
    --max-inflight 16 --alerts-jsonl alerts.jsonl
```

| method | path | |
| --- | --- | --- |
| POST | `/v1/procurement/messages` | the buyer request; returns production's reply |
| GET | `/shadow/status` | live counts, monitors, alerts, isolation, shed and failed shadow runs |
| GET | `/healthz` | |

How the proxy handles a request:

- **Production first.** The proxy forks the cart, serves production and returns its
  reply. A request is served one at a time per cart, so the fork is exactly the state
  production acts on.
- **Candidate in the background.** If the session is routed, the candidate runs as a
  background task, bounded by `--max-inflight`. Excess shadow work is **shed**, never
  queued in front of users. Shadow runs also have a timeout.
- **Production's response never depends on the candidate.** An exception, a timeout or
  shed work is counted and never surfaced.
- **Where production runs.** It runs in process (the agent and its cart store), or
  upstream: any HTTP service that returns the reply with the cart before and after.
- **Same evidence path.** Pairs go through the same collector as the batch experiments.

### Live candidates

```bash
ANTHROPIC_API_KEY=... uv run shadow-eval simulate --candidate model:<id> \
    --traffic 20000 --rate 0.05 --shadow-budget 5
```

- A live candidate is refused without `--shadow-budget`.
- The cap is hard: no shadow run starts if the costliest run so far would cross it, and
  the experiment ends `stopped_on_budget`.
- `--judge llm` has its own `--judge-budget`.

## Results (offline; scripted agent, simulated telemetry)

### Self-test: 16/16

`shadow-eval selftest` runs on 100,000 synthetic requests at a 5% rate and takes 149 s.
`--quick` uses 40,000 requests.

| check | result |
| --- | --- |
| `router` | 4.96% of 100,000 units shadowed (99.9% CI 4.74–5.20%); 5% ⊂ 10%; 0 sticky violations; two salts overlap 0.23% (independent ≈ 0.25%) |
| `pii_never_stored` | 1,050 distinct personal values in the traffic, 0 found in 31.4 MB of stored records and trajectories |
| `isolation_sandbox` | 2,446 shadow runs audited (2,137 wrote to their sandbox), 0 production writes; production state after 8,000 requests identical to a production-only replay |
| `isolation_leak_detected` | shadow wired to production backends: 2,137 of 2,137 writing runs caught; verdict `unsafe_isolation` |
| `grader_no_false_failures` | 23,832 fault-free runs, 0 graded failing; faulty runs failing: `garble_total` 220/220, `loop_abort` 13/13, `wrong_supplier` 204/204, `skip_dea_note` 372/1,443 (it only bites on controlled items) |
| `aa_no_alert` | A/A, 4,776 pairs: no alert on any metric; `keep_watching` |
| `regression_detected` | 3-point regression blocked at pair 900 of a 4,776-pair budget; estimate −3.0 pts |
| `improvement_not_flagged` | better candidate: Δ +1.68 pts (CS +0.63 to +2.84), `safe`, `promote` |
| `latency_guardrail` | slower candidate: latency alert at pair 476 (median 14.5 s → 16.2 s), no quality alert |
| `error_guardrail` | candidate hanging on 2% of requests: errors alert at pair 387 (shadow error rate 3.4%) |
| `false_alarm_controlled` | 2,000 A/A replicates × 5,000 pairs at α = 2%: betting 0.95% (CI 0.61–1.48%), mSPRT 0.50%, naive peeking 15.40%; betting detects the regression in 100% (median 846 pairs) |
| `vectorised_agrees` | 25 streams × 3,000 pairs: 0 disagreements between the streaming and vectorised tests |
| `logged_replay_matches` | 1,574 pairs: replaying production's logged answers gives the same outcomes as re-executing it |
| `judge_budget_cap` | $0.01 budget: 9 pairs judged, $0.0093 spent, sampling stopped |
| `alert_delivery` | 2 alerts, both received by a webhook with valid signatures; a failing sink recorded on each; the experiment ran to the end |
| `proxy_never_blocks_prod` | 120 requests, all shadowed: a candidate that always crashes changed 0 production responses (120 failures counted, 0 surfaced) |

### Calibration: why the dashboard can be watched continuously

`shadow-eval calibrate --replicates 1000` simulates the paired outcome stream with the
outcome probabilities **measured on the end-to-end experiments**:

- A/A per-side discordance: 3.1%.
- Regression: P(worse) 5.8%, P(better) 2.9%.

Every method runs on the same streams, with 5,000 pairs per replicate at α = 2% and a
peek every 50 pairs.

| rule | anytime-valid? | false alarms (A/A) [95% CI] | detected | pairs to detect (median / p90) |
| --- | --- | --- | --- | --- |
| **Betting e-process (alerts)** | exact | **1.0% [0.5%, 1.8%]** | 100% | 859 / 1,872 |
| Mixture SPRT | asymptotic | 0.3% [0.1%, 0.9%] | 100% | 940 / 1,976 |
| Naive peeking (z-test every look) | no | **15.4% [13.3%, 17.8%]** | 100% | 300 / 900 |
| Fixed-horizon z-test | single look | 2.5% [1.7%, 3.7%] | 100% | 5,000 / 5,000 |

- **Naive peeking** is fastest because it is wrong: it raises a false alarm 7.7 times as
  often as promised.
- **Betting** stays within α however often anyone looks, and stops about six times
  earlier than the fixed-horizon test.
- **Fixed-horizon at 2.5%.** Its interval contains α, which is what "consistent with α"
  means in the UI.

## Modules

```
src/shadow_eval/
├── traffic.py        # synthetic production traffic, JSONL request logs (with optional logged production answers)
├── pii.py            # keyed pseudonyms, dropped personal fields, free-text scrubbing
├── router.py         # salted-hash, sticky, monotone traffic splitter
├── isolation.py      # production cart store + write journal, cart forks, sandbox, isolation audit
├── versions.py       # agent versions, planted faults, telemetry profiles, live `model:<id>` versions
├── execute.py        # runs a version on a request through the real agent; arm observations
├── online_grader.py  # expectations from observable state; silent programmatic checks
├── judge.py          # budget-capped pairwise judge sampling (rubric offline, any LLM provider live)
├── sequential.py     # betting e-process, EB confidence sequence, mSPRT, naive peeking (+ vectorised forms)
├── metrics.py        # per-metric monitors, nulls, α allocation, statuses
├── alerts.py         # alerts and sinks: log, JSONL, signed webhook / Slack
├── collector.py      # one pair → grade, judge, monitor, alert, PII-free record (shared by batch and proxy)
├── experiment.py     # the batch experiment: route, fork, run, audit, collect, verdict, persistence
├── calibration.py    # false-alarm and power study per method
├── proxy.py          # the live ASGI shadow proxy (in-process or upstream production)
├── selftest.py       # planted-truth checks
└── cli.py            # info | versions | simulate | traffic | experiments | show | calibrate | selftest | proxy
```

## API (`/api/v1/shadow-eval`)

| method | path | |
| --- | --- | --- |
| GET | `/overview` | versions, faults, grader checks, monitors and α, defaults, live availability, latest experiment, calibration, self-test |
| GET / POST | `/experiments` | list / run an experiment (409 while one is running; 422 for a live candidate or LLM judge without a key, or an unknown version) |
| GET | `/experiments/{id}` | routing, isolation, arms, monitors with history, alerts, judge ledger, verdict |
| GET | `/experiments/{id}/pairs?outcome=&failure=&arm=&judged=&with_trajectories=` | paged pair records with counts |
| GET | `/experiments/{id}/pairs/{index}/trajectories` | both arms' full trajectories (kept for the first disagreements) |
| GET / POST | `/calibration`, `/calibration/run` | stored study / run one (optionally measured from saved experiments) |
| GET / POST | `/selftest`, `/selftest/run?quick=` | stored result / run it |

## UI (`/projects/shadow-eval`)

- **Monitor.**
  - The experiment launcher and the verdict.
  - A banner on every offline run.
  - One card per metric.
  - The selected metric's history: the estimate and confidence band, then the
    e-value on a log scale with its 1/α line. A shared crosshair, alert and safe markers
    and a table view come with it.
  - Alerts with their deliveries.
  - Arm statistics, with telemetry labelled by origin.
- **Pairs.**
  - Every pair, filterable by outcome (default: arms disagree), failed check and
    judge.
  - Each row opens a sheet with both replies, the failed checks, the carts before and
    after (lines added by the request in bold), the judge's verdict, the offline-only
    planted fault and both full trajectories.
- **Routing & isolation.** Routing counts, the isolation audit, the judge ledger, the
  traffic mix, planted truth against grader verdicts, and the versions table.
- **Calibration.** The A/A false-alarm and regression detection curves per method, with
  the table above, and a launcher.
- **Self-test.** Run the checks and read the results.

## Limitations

- **No live traffic or live model has been shadowed here.** The offline versions show
  that the pipeline catches what it should and nothing else. They say nothing about a
  real candidate.
- **Simulated latency and cost are a stated model, not measurements.** The guardrails'
  logic is real; the numbers they watch offline are not.
- **The grader covers this agent's job.** It checks the cart and the reply against
  observable state. Errors it cannot see, such as tone or unhelpful phrasing, are for
  the judge, and the offline rubric judge cannot know which supplier was cheapest. That
  is why the two are paired.
- **`skip_dea_note` is graded failing only on controlled items** (372 of 1,443 firings).
  This is by design: elsewhere the fault changes nothing a buyer would see.
- **Bonferroni is conservative.** A correlated family (latency and cost move together)
  spends more α than it needs.
- **Shadowing doubles agent cost for the shadowed share.** Size the rate and the budget
  together.

## Acceptance criteria

- [x] Shadow side effects never reach production state, tested: `isolation_sandbox` (0 writes, identical final state) and `isolation_leak_detected` (a miswired shadow is caught on every write).
- [x] False-alarm rate ≤ α under A/A simulation: `false_alarm_controlled` (0.95% at α = 2% over 2,000 replicates) and `aa_no_alert` end to end.
- [x] Detects an injected 3% regression within the simulated budget: `regression_detected` (blocked at pair 900 of 4,776; 100% of calibration replicates, median 846 pairs).
