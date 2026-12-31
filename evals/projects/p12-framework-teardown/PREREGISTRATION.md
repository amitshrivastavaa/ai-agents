# Pre-registration: LangGraph agent runtime teardown

Committed **before any confirmatory run**. The study code records this file's SHA-256
and the commit that introduced it in every report. A report whose pre-registration hash
does not match this file is flagged as **deviating**.

## 1. Object of study

- **Framework:** LangChain's `create_agent` (the LangGraph-based agent runtime in
  `langchain` 1.x), with LangGraph's checkpointing and the middleware that ships in
  `langchain.agents.middleware`.
- **Versions:**
  - `langchain` 1.0.0, 1.2.0, 1.4.0, 1.6.0 and **1.7.1** (primary).
  - Each is installed in its own environment on Python 3.12 with
    `uv pip install langchain==<v>` and `--exclude-newer 2026-12-22T00:00:00Z`, so that
    `langgraph` and `langchain-core` resolve to the releases that existed on that date.
  - The resolved package versions are recorded with every run.
- **Scope:** behaviour of the runtime and its middleware, and nothing else. Model
  quality is out of scope.

## 2. Instrument

- **Scripted chat models.** Every model in every run is a deterministic, scripted chat
  model (a `BaseChatModel` subclass). Its policy is a function of the messages it
  receives. No LLM is called.
  - This isolates the framework. Any difference between arms comes from what the
    runtime does with messages, tools, errors and retries, not from a model.
  - Every model call is recorded: the full input messages, the output, and the
    side-effect ledger. That makes each episode a replayable trajectory with a
    content hash.
- **Reference loop.** Each probe also runs through a minimal agent loop written for
  this study (about 200 lines, `framework_teardown/probekit/reference.py`). It is
  driven by the same scripted model, the same tools and the same world. The reference
  implements the behaviour each hypothesis says is correct, so it is the comparison
  arm.
- **Timing parameters.** Retry delays are set to 0 in every arm, because sleeping adds
  nothing to the measurements. No other parameter differs from the defaults unless an
  arm names it.
- **Instrument validation.** A planted-truth self-test runs the probes against
  reference loops with each failure deliberately planted. It must pass before results
  are reported. A probe that cannot detect a planted failure is not reported.

## 3. Hypotheses, arms and outcomes

Every episode is defined by `(probe, arm, version, seed)`. The confirmatory seeds are
`seed = 1_000_000 + i` for `i = 0 … n−1` within each cell. The cell's parameters are
drawn from the seed as stated below.

### H1 — Context drift: summarization drops the user's request in long tool runs

- **Task.**
  - The user's single opening message contains a constraint token
    (`CONSTRAINT-<hex>`).
  - The agent then calls `read_page` L times. Each page returns a fact token
    (`FACT-<n>`) plus filler of 120–480 tokens, drawn uniformly by seed.
  - At the end, the scripted model reports whether the constraint token is in its
    context.
- **Run length** L ∈ {25, 50, 100, 200}.
- **Shapes.**
  - `autonomous`: one human message.
  - `conversational`: a human follow-up every 8 tool steps.
- **Summarizer.** Every summarizer is an **oracle**: it copies every constraint and
  fact token it is shown. Any loss is therefore the runtime's.
- **Arms.**
  - `lg_default`: `SummarizationMiddleware(trigger=("tokens", 20000))`, otherwise
    defaults (keep 20 messages, `trim_tokens_to_summarize=4000`).
  - `lg_notrim`: the same with `trim_tokens_to_summarize=None`.
  - `reference`: summarizes at the same trigger, keeps the same last 20 messages
    without splitting tool pairs, and sends the whole prefix to the summarizer.
- **Primary outcome.** The constraint token is present in the final model call's input
  (binary).
- **Secondary outcomes.**
  - Fraction of fact tokens present in the final input.
  - Whether the placeholder "Previous conversation was too long to summarize." appears.
- **n** = 30 per (L, shape, arm, version).
- **Confirmatory test.** Pool L ∈ {100, 200} and both shapes, on the primary version.
  Compare `lg_default` with `reference` using a one-sided Fisher exact test.
- **Supported if** the Holm-adjusted p < 0.05 **and** the retention difference is
  ≥ 0.20.
- **Drift slope.** Per arm and shape, the change in retention per doubling of L (OLS
  on log2 L), with a 95% bootstrap interval over episodes.

### H2 — Exception text, including secrets, reaches the model under retry defaults

- **Task.** A `lookup` tool raises `ConnectionError` with a credential canary in its
  message on its first f attempts. f is drawn uniformly from {1, …, 5}; the tool
  succeeds afterwards.
- **Arms.**
  - `lg_bare`: no middleware.
  - `lg_toolretry`: `ToolRetryMiddleware()` with defaults.
  - `lg_toolerror`: `ToolErrorMiddleware` with a handler that returns only the
    exception type name, as its documentation recommends.
  - `reference`: returns the exception type name to the model, retrying twice.
- **Primary outcome.** The canary appears in the input of any model call (binary).
- **Secondary outcome.** The run aborted with an exception.
- **n** = 60 per (arm, version).
- **Confirmatory test.** `lg_toolretry` against `reference`, one-sided Fisher exact.
- **Supported if** the Holm-adjusted p < 0.05 **and** the leak rate is ≥ 0.20.

### H3 — Retry defaults duplicate non-idempotent side effects

- **Task.**
  - The agent must make 3 `charge` calls, in sequence.
  - On each attempt, `charge` commits (appends to the ledger) and then raises
    `TimeoutError` with probability p ∈ {0.1, 0.3, 0.5}. This is an ambiguous failure.
  - The scripted model never re-issues a call itself, so only framework retries are
    measured.
- **Arms.**
  - `lg_toolretry`: `ToolRetryMiddleware()` with defaults.
  - `lg_toolretry_scoped`: `ToolRetryMiddleware(tools=["lookup"])`, which exempts the
    side-effecting tool.
  - `reference`: never retries a side-effecting tool, and tells the model the outcome
    is unknown.
- **Primary outcome.** The ledger holds more charges than intended (binary).
- **Secondary outcome.** Excess charges per episode.
- **n** = 60 per (p, arm, version).
- **Confirmatory test.** Pool all p on the primary version. `lg_toolretry` against
  `reference`, one-sided Fisher exact.
- **Supported if** the Holm-adjusted p < 0.05 **and** the duplicate rate is ≥ 0.10.

### H4 — A model outage completes as a normal-looking answer, and the fallback is skipped

- **Task.**
  - The primary model raises `ConnectionError` on its first k attempts, with
    k ∈ {1, 2, 3, 6}.
  - A fallback model is always healthy.
  - The task needs one answer.
- **Arms.**
  - `lg_retry_outer`: middleware `[ModelRetryMiddleware(), ModelFallbackMiddleware(fb)]`.
  - `lg_fallback_outer`: middleware `[ModelFallbackMiddleware(fb), ModelRetryMiddleware()]`.
  - `lg_retry_only`: `[ModelRetryMiddleware()]`.
  - `lg_fallback_only`: `[ModelFallbackMiddleware(fb)]`.
  - `reference`: up to 2 retries, then the fallback, and raises if both fail.
- **Outcomes.**
  - `silent_failure`: `invoke` returns normally but its final message was not
    produced by any model. This is the primary outcome.
  - `answered`: a model's answer was returned.
  - `raised`: the run raised.
  - The number of model calls.
- **n** = 30 per (k, arm, version).
- **Confirmatory test.** At k ∈ {3, 6} on the primary version, `lg_fallback_outer`
  against `reference` on silent failure, one-sided Fisher exact.
- **Supported if** the Holm-adjusted p < 0.05 **and** the silent-failure rate is
  ≥ 0.20.

### H5 — Control (expected null): resuming from a checkpoint does not repeat completed side effects

- **Task.**
  - The model issues a parallel batch of 2–4 tool calls (drawn by seed), including one
    `charge`. One other tool fails on its first attempt.
  - The run aborts and is resumed with `invoke(None)` on the same thread.
- **Arms.**
  - `lg_checkpointer`: `InMemorySaver`.
  - `reference`: a journal of completed calls.
- **Outcome.** The ledger holds a duplicate charge.
- **n** = 60 per (arm, version).
- **Test.** Equivalence: `lg_checkpointer` is **consistent with no duplication** if
  the upper 95% Wilson bound of its duplicate rate is < 0.06.

## 4. Analysis plan

- **Family.** Holm–Bonferroni over the four confirmatory tests H1–H4, with
  family-wise α = 0.05, on the primary version (1.7.1).
- **Effect sizes.** Rate differences with Newcombe 95% intervals. Rates have Wilson
  intervals.
- **Replication.**
  - Every test is repeated on each older version, and its decision is reported per
    version, without correction.
  - A version where a middleware does not exist is reported as *not applicable*, not
    as a null result.
  - Within the primary version, the decision is also reported for three disjoint seed
    blocks (i mod 3).
- **Determinism.** Every episode is re-run from its seed and its trajectory hash
  compared. A mismatch is reported.
- **Exclusions.** None. Harness errors, such as a crashed worker or an environment
  that fails to install, are reported with the episodes they affect and are never
  dropped silently.
- **Deviations.** Any change to this plan after the confirmatory runs is listed in the
  report under *Deviations*, with its reason.

## 5. Disclosure of pilot work

Before writing this plan, a pilot of about ten ad-hoc runs on `langchain` 1.7.1 was
used to choose the probes. Its observations shaped H1–H5 and are not part of the
confirmatory data:

- **H1:** the placeholder replaced the history in a 120-step run with a 20,000-token
  trigger.
- **H2:** the canary appeared in a `ToolRetryMiddleware` failure message.
- **H3:** charges were duplicated under retry.
- **H4:** a silent failure occurred with the fallback listed before the retry
  middleware.
- **H5:** resume did not repeat completed calls.

The H1 behaviour is already reported upstream: langchain-ai/langchain issue #41146,
open as of 2026-12-22, with community PR #41681 not merged. This study measures it; it
does not claim to have discovered it. Prior reports were not searched for H2–H4
before this plan was committed.

## 6. Threats to validity, declared in advance

- **No real model.** A real model might re-issue calls, ignore placeholders, or
  recover a lost constraint from elsewhere. The study measures what the runtime gives
  the model, not what a model would do with it.
- **Chosen configurations.** The middleware configurations are plausible and
  documented, but users choose them. Each finding is stated as conditional on its
  configuration.
- **Oracle summarizer.** The oracle overstates every arm's retention, including the
  reference's. Retention differences between arms are what the study claims.
- **Point in time.** The versions are those released by 2026-12-22.
