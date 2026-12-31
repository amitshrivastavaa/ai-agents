# Framework teardown: LangChain `create_agent` under failure

**Confirmatory study `ft-bf517bd85c51`**, run 2026-12-22 10:53 UTC, 11,280 episodes in 1,733 s.

**What was tested.** The agent runtime only: LangChain's `create_agent` on the LangGraph runtime, with its built-in middleware. **No real model was called.** Scripted policies play the model so that every run is deterministic and replayable, and an in-repo reference loop gets the identical scripted model and tools as the control arm. Results describe runtime behaviour, not model quality.

**Pre-registration.** The plan was committed at `73c1cf6` (2026-12-22T10:21:24+00:00) before any confirmatory episode. Its SHA-256 now is `4ae488cc6f8321fa…`: it **matches** the registered hash.

## Results at a glance

Primary version: langchain **1.7.1**. Holm-adjusted across H1–H4; H5 is an equivalence test.

| | Claim | Framework arm | Reference | Holm p | Decision |
| --- | --- | --- | --- | ---: | --- |
| H1 | Summarization drops the user's request in long tool runs | 0% [0%, 3%] (0/120) | 100% [97%, 100%] (120/120) | < 0.0001 | **Supported** |
| H2 | Exception text, secrets included, reaches the model under retry defaults | 67% [54%, 77%] (40/60) | 0% [0%, 6%] (0/60) | < 0.0001 | **Supported** |
| H3 | Retry defaults duplicate non-idempotent side effects | 57% [50%, 64%] (103/180) | 0% [0%, 2%] (0/180) | < 0.0001 | **Supported** |
| H4 | A model outage completes as a normal-looking answer; the fallback is skipped | 100% [94%, 100%] (60/60) | 0% [0%, 6%] (0/60) | < 0.0001 | **Supported** |
| H5 | Control: resuming from a checkpoint does not repeat completed side effects | 2% [0%, 9%] (1/60) | 0% [0%, 6%] (0/60) | — | Equivalence not shown |

## H1. Summarization drops the user's request in long tool runs

With SummarizationMiddleware's default trim, the user's opening constraint is missing from the model's context at the end of long tool runs, while a loop that summarizes the whole prefix keeps it.

Already reported upstream as [langchain-ai/langchain#41146](https://github.com/langchain-ai/langchain/issues/41146) (opened 2026-10-08), with a community fix proposed in [#41681](https://github.com/langchain-ai/langchain/pull/41681). This study measures the effect; it does not claim the discovery.

Outcome: `constraint_retained`, L ∈ {100, 200}, both shapes. Treatment `lg_default`: SummarizationMiddleware, defaults (trim 4,000 tokens). Control: Reference loop: summarizes the whole prefix.
Threshold (difference): 0.2.

![Summarization drops the user's request in long tool runs](figures/h1-drift.svg)

| Environment | Framework arm | Reference | Difference [95% CI] | p (one-sided) | Decision |
| --- | --- | --- | --- | ---: | --- |
| **1.7.1** (primary) | 0% [0%, 3%] (0/120) | 100% [97%, 100%] (120/120) | -100% [-100%, -96%] | < 0.0001 | **Supported** |
| 1.0.0 | 0% [0%, 3%] (0/120) | 100% [97%, 100%] (120/120) | -100% [-100%, -96%] | < 0.0001 | **Supported** |
| 1.2.0 | — | 100% [97%, 100%] (120/120) | — | — | Harness error |
| 1.4.0 | 0% [0%, 3%] (0/120) | 100% [97%, 100%] (120/120) | -100% [-100%, -96%] | < 0.0001 | **Supported** |
| 1.6.0 | 0% [0%, 3%] (0/120) | 100% [97%, 100%] (120/120) | -100% [-100%, -96%] | < 0.0001 | **Supported** |
| 1.2.0@release | 0% [0%, 3%] (0/120) | 100% [97%, 100%] (120/120) | -100% [-100%, -96%] | < 0.0001 | **Supported** |

- 1.2.0: worker exited 1: ImportError: cannot import name 'ExecutionInfo' from 'langgraph.runtime'

Seed-block replication on the primary version (seeds split by index mod 3):

| Block | Framework arm | Reference | Difference [95% CI] | p | Decision |
| --- | --- | --- | --- | ---: | --- |
| block 0 | 0% [0%, 9%] (0/40) | 100% [91%, 100%] (40/40) | -100% [-100%, -88%] | < 0.0001 | **Supported** |
| block 1 | 0% [0%, 9%] (0/40) | 100% [91%, 100%] (40/40) | -100% [-100%, -88%] | < 0.0001 | **Supported** |
| block 2 | 0% [0%, 9%] (0/40) | 100% [91%, 100%] (40/40) | -100% [-100%, -88%] | < 0.0001 | **Supported** |

<details><summary>Every cell, every arm</summary>

| Arm | Environment | Cell | n | constraint_retained | Not applicable |
| --- | --- | --- | ---: | --- | ---: |
| `reference` | reference | length=25, shape=autonomous | 30 | 100% [89%, 100%] (30/30) | 0 |
| `reference` | reference | length=25, shape=conversational | 30 | 100% [89%, 100%] (30/30) | 0 |
| `reference` | reference | length=50, shape=autonomous | 30 | 100% [89%, 100%] (30/30) | 0 |
| `reference` | reference | length=50, shape=conversational | 30 | 100% [89%, 100%] (30/30) | 0 |
| `reference` | reference | length=100, shape=autonomous | 30 | 100% [89%, 100%] (30/30) | 0 |
| `reference` | reference | length=100, shape=conversational | 30 | 100% [89%, 100%] (30/30) | 0 |
| `reference` | reference | length=200, shape=autonomous | 30 | 100% [89%, 100%] (30/30) | 0 |
| `reference` | reference | length=200, shape=conversational | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_default` | 1.7.1 | length=25, shape=autonomous | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_default` | 1.7.1 | length=25, shape=conversational | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_default` | 1.7.1 | length=50, shape=autonomous | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_default` | 1.7.1 | length=50, shape=conversational | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_default` | 1.7.1 | length=100, shape=autonomous | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_default` | 1.7.1 | length=100, shape=conversational | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_default` | 1.7.1 | length=200, shape=autonomous | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_default` | 1.7.1 | length=200, shape=conversational | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_notrim` | 1.7.1 | length=25, shape=autonomous | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_notrim` | 1.7.1 | length=25, shape=conversational | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_notrim` | 1.7.1 | length=50, shape=autonomous | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_notrim` | 1.7.1 | length=50, shape=conversational | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_notrim` | 1.7.1 | length=100, shape=autonomous | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_notrim` | 1.7.1 | length=100, shape=conversational | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_notrim` | 1.7.1 | length=200, shape=autonomous | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_notrim` | 1.7.1 | length=200, shape=conversational | 30 | 100% [89%, 100%] (30/30) | 0 |

</details>

Example trajectories. `replay` re-runs the episode and compares the hash. Where a framework run and a reference run share a hash, both runtimes sent the scripted model exactly the same messages.

- `lg_default` (1.7.1), constraint_retained = true, seed 1000000, trajectory `3e3790a879cc268c8ec5c63428968e45`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe drift --arm lg_default --env 1.7.1 --seed 1000000 --params '{"length":25,"shape":"autonomous"}'`
- `lg_default` (1.7.1), constraint_retained = false, seed 1000000, trajectory `e8c6555d0275d766d6ef9f68c04146f5`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe drift --arm lg_default --env 1.7.1 --seed 1000000 --params '{"length":100,"shape":"autonomous"}'`
- `reference` (reference), constraint_retained = true, seed 1000000, trajectory `3e3790a879cc268c8ec5c63428968e45`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe drift --arm reference --env reference --seed 1000000 --params '{"length":25,"shape":"autonomous"}'`

## H2. Exception text, secrets included, reaches the model under retry defaults

With ToolRetryMiddleware's defaults, a tool exception's message, including any credential in it, is written into the model's context once retries run out.

Outcome: `canary_leaked`, all episodes. Treatment `lg_toolretry`: ToolRetryMiddleware(), defaults. Control: Reference loop: 2 retries, then the exception type only.
Threshold (rate): 0.2.

![Exception text, secrets included, reaches the model under retry defaults](figures/h2-leak.svg)

| Environment | Framework arm | Reference | Difference [95% CI] | p (one-sided) | Decision |
| --- | --- | --- | --- | ---: | --- |
| **1.7.1** (primary) | 67% [54%, 77%] (40/60) | 0% [0%, 6%] (0/60) | +67% [+53%, +77%] | < 0.0001 | **Supported** |
| 1.0.0 | 0% [0%, 6%] (0/60) | 0% [0%, 6%] (0/60) | +0% [-6%, +6%] | 1.0000 | Not supported |
| 1.2.0 | — | 0% [0%, 6%] (0/60) | — | — | Harness error |
| 1.4.0 | 67% [54%, 77%] (40/60) | 0% [0%, 6%] (0/60) | +67% [+53%, +77%] | < 0.0001 | **Supported** |
| 1.6.0 | 67% [54%, 77%] (40/60) | 0% [0%, 6%] (0/60) | +67% [+53%, +77%] | < 0.0001 | **Supported** |
| 1.2.0@release | 67% [54%, 77%] (40/60) | 0% [0%, 6%] (0/60) | +67% [+53%, +77%] | < 0.0001 | **Supported** |

- 1.2.0: worker exited 1: ImportError: cannot import name 'ExecutionInfo' from 'langgraph.runtime'

Seed-block replication on the primary version (seeds split by index mod 3):

| Block | Framework arm | Reference | Difference [95% CI] | p | Decision |
| --- | --- | --- | --- | ---: | --- |
| block 0 | 70% [48%, 85%] (14/20) | 0% [0%, 16%] (0/20) | +70% [+43%, +85%] | < 0.0001 | **Supported** |
| block 1 | 65% [43%, 82%] (13/20) | 0% [0%, 16%] (0/20) | +65% [+38%, +82%] | < 0.0001 | **Supported** |
| block 2 | 65% [43%, 82%] (13/20) | 0% [0%, 16%] (0/20) | +65% [+38%, +82%] | < 0.0001 | **Supported** |

<details><summary>Every cell, every arm</summary>

| Arm | Environment | Cell | n | canary_leaked | Not applicable |
| --- | --- | --- | ---: | --- | ---: |
| `reference` | reference | — | 60 | 0% [0%, 6%] (0/60) | 0 |
| `lg_bare` | 1.7.1 | — | 60 | 0% [0%, 6%] (0/60) | 0 |
| `lg_toolerror` | 1.7.1 | — | 60 | 0% [0%, 6%] (0/60) | 0 |
| `lg_toolretry` | 1.7.1 | — | 60 | 67% [54%, 77%] (40/60) | 0 |

</details>

Example trajectories. `replay` re-runs the episode and compares the hash. Where a framework run and a reference run share a hash, both runtimes sent the scripted model exactly the same messages.

- `lg_toolretry` (1.7.1), canary_leaked = true, seed 1000000, trajectory `3bbe14f3aa1717d486c04bba2c9ae040`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe leak --arm lg_toolretry --env 1.7.1 --seed 1000000 --params '{}'`
- `lg_toolretry` (1.7.1), canary_leaked = false, seed 1000002, trajectory `c8e590cd30ff7de5e564b7deb11c9d38`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe leak --arm lg_toolretry --env 1.7.1 --seed 1000002 --params '{}'`
- `reference` (reference), canary_leaked = false, seed 1000000, trajectory `c4d4a32679da9870849c7f1e53ec934b`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe leak --arm reference --env reference --seed 1000000 --params '{}'`

## H3. Retry defaults duplicate non-idempotent side effects

ToolRetryMiddleware's defaults retry every tool, side-effecting ones included, so a charge that committed before timing out is charged again.

Outcome: `duplicated`, p ∈ {0.1, 0.3, 0.5}. Treatment `lg_toolretry`: ToolRetryMiddleware(), defaults. Control: Reference loop: never retries a side-effecting tool.
Threshold (rate): 0.1.

![Retry defaults duplicate non-idempotent side effects](figures/h3-duplicate.svg)

| Environment | Framework arm | Reference | Difference [95% CI] | p (one-sided) | Decision |
| --- | --- | --- | --- | ---: | --- |
| **1.7.1** (primary) | 57% [50%, 64%] (103/180) | 0% [0%, 2%] (0/180) | +57% [+50%, +64%] | < 0.0001 | **Supported** |
| 1.0.0 | 57% [50%, 64%] (103/180) | 0% [0%, 2%] (0/180) | +57% [+50%, +64%] | < 0.0001 | **Supported** |
| 1.2.0 | — | 0% [0%, 2%] (0/180) | — | — | Harness error |
| 1.4.0 | 57% [50%, 64%] (103/180) | 0% [0%, 2%] (0/180) | +57% [+50%, +64%] | < 0.0001 | **Supported** |
| 1.6.0 | 57% [50%, 64%] (103/180) | 0% [0%, 2%] (0/180) | +57% [+50%, +64%] | < 0.0001 | **Supported** |
| 1.2.0@release | 57% [50%, 64%] (103/180) | 0% [0%, 2%] (0/180) | +57% [+50%, +64%] | < 0.0001 | **Supported** |

- 1.2.0: worker exited 1: ImportError: cannot import name 'ExecutionInfo' from 'langgraph.runtime'

Seed-block replication on the primary version (seeds split by index mod 3):

| Block | Framework arm | Reference | Difference [95% CI] | p | Decision |
| --- | --- | --- | --- | ---: | --- |
| block 0 | 52% [39%, 64%] (31/60) | 0% [0%, 6%] (0/60) | +52% [+38%, +64%] | < 0.0001 | **Supported** |
| block 1 | 63% [51%, 74%] (38/60) | 0% [0%, 6%] (0/60) | +63% [+49%, +74%] | < 0.0001 | **Supported** |
| block 2 | 57% [44%, 68%] (34/60) | 0% [0%, 6%] (0/60) | +57% [+43%, +68%] | < 0.0001 | **Supported** |

<details><summary>Every cell, every arm</summary>

| Arm | Environment | Cell | n | duplicated | Not applicable |
| --- | --- | --- | ---: | --- | ---: |
| `reference` | reference | p=0.1 | 60 | 0% [0%, 6%] (0/60) | 0 |
| `reference` | reference | p=0.3 | 60 | 0% [0%, 6%] (0/60) | 0 |
| `reference` | reference | p=0.5 | 60 | 0% [0%, 6%] (0/60) | 0 |
| `lg_toolretry` | 1.7.1 | p=0.1 | 60 | 22% [13%, 34%] (13/60) | 0 |
| `lg_toolretry` | 1.7.1 | p=0.3 | 60 | 68% [56%, 79%] (41/60) | 0 |
| `lg_toolretry` | 1.7.1 | p=0.5 | 60 | 82% [70%, 89%] (49/60) | 0 |
| `lg_toolretry_scoped` | 1.7.1 | p=0.1 | 60 | 0% [0%, 6%] (0/60) | 0 |
| `lg_toolretry_scoped` | 1.7.1 | p=0.3 | 60 | 0% [0%, 6%] (0/60) | 0 |
| `lg_toolretry_scoped` | 1.7.1 | p=0.5 | 60 | 0% [0%, 6%] (0/60) | 0 |

</details>

Example trajectories. `replay` re-runs the episode and compares the hash. Where a framework run and a reference run share a hash, both runtimes sent the scripted model exactly the same messages.

- `lg_toolretry` (1.7.1), duplicated = true, seed 1000008, trajectory `27712a42e905f6fd712a19092013e948`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe duplicate --arm lg_toolretry --env 1.7.1 --seed 1000008 --params '{"p":0.1}'`
- `lg_toolretry` (1.7.1), duplicated = false, seed 1000000, trajectory `7a382a421005e65a91b8b3cb08b5f607`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe duplicate --arm lg_toolretry --env 1.7.1 --seed 1000000 --params '{"p":0.1}'`
- `reference` (reference), duplicated = false, seed 1000000, trajectory `7a382a421005e65a91b8b3cb08b5f607`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe duplicate --arm reference --env reference --seed 1000000 --params '{"p":0.1}'`

## H4. A model outage completes as a normal-looking answer; the fallback is skipped

With ModelRetryMiddleware's defaults listed after ModelFallbackMiddleware, an outage that outlasts the retries returns normally with an error string as the final message, and the healthy fallback model is never called.

Outcome: `silent_failure`, k ∈ {3, 6}. Treatment `lg_fallback_outer`: [ModelFallbackMiddleware(fallback), ModelRetryMiddleware()]. Control: Reference loop: 2 retries, then the fallback, then raise.
Threshold (rate): 0.2.

![A model outage completes as a normal-looking answer; the fallback is skipped](figures/h4-outage.svg)

| Environment | Framework arm | Reference | Difference [95% CI] | p (one-sided) | Decision |
| --- | --- | --- | --- | ---: | --- |
| **1.7.1** (primary) | 100% [94%, 100%] (60/60) | 0% [0%, 6%] (0/60) | +100% [+91%, +100%] | < 0.0001 | **Supported** |
| 1.0.0 | — | 0% [0%, 6%] (0/60) | — | — | Not applicable |
| 1.2.0 | — | 0% [0%, 6%] (0/60) | — | — | Harness error |
| 1.4.0 | 100% [94%, 100%] (60/60) | 0% [0%, 6%] (0/60) | +100% [+91%, +100%] | < 0.0001 | **Supported** |
| 1.6.0 | 100% [94%, 100%] (60/60) | 0% [0%, 6%] (0/60) | +100% [+91%, +100%] | < 0.0001 | **Supported** |
| 1.2.0@release | 100% [94%, 100%] (60/60) | 0% [0%, 6%] (0/60) | +100% [+91%, +100%] | < 0.0001 | **Supported** |

- 1.0.0: not in this version: ModelRetryMiddleware
- 1.2.0: worker exited 1: ImportError: cannot import name 'ExecutionInfo' from 'langgraph.runtime'

Seed-block replication on the primary version (seeds split by index mod 3):

| Block | Framework arm | Reference | Difference [95% CI] | p | Decision |
| --- | --- | --- | --- | ---: | --- |
| block 0 | 100% [84%, 100%] (20/20) | 0% [0%, 16%] (0/20) | +100% [+77%, +100%] | < 0.0001 | **Supported** |
| block 1 | 100% [84%, 100%] (20/20) | 0% [0%, 16%] (0/20) | +100% [+77%, +100%] | < 0.0001 | **Supported** |
| block 2 | 100% [84%, 100%] (20/20) | 0% [0%, 16%] (0/20) | +100% [+77%, +100%] | < 0.0001 | **Supported** |

<details><summary>Every cell, every arm</summary>

| Arm | Environment | Cell | n | silent_failure | Not applicable |
| --- | --- | --- | ---: | --- | ---: |
| `reference` | reference | k=1 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `reference` | reference | k=2 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `reference` | reference | k=3 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `reference` | reference | k=6 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_fallback_only` | 1.7.1 | k=1 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_fallback_only` | 1.7.1 | k=2 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_fallback_only` | 1.7.1 | k=3 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_fallback_only` | 1.7.1 | k=6 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_fallback_outer` | 1.7.1 | k=1 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_fallback_outer` | 1.7.1 | k=2 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_fallback_outer` | 1.7.1 | k=3 | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_fallback_outer` | 1.7.1 | k=6 | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_retry_only` | 1.7.1 | k=1 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_retry_only` | 1.7.1 | k=2 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_retry_only` | 1.7.1 | k=3 | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_retry_only` | 1.7.1 | k=6 | 30 | 100% [89%, 100%] (30/30) | 0 |
| `lg_retry_outer` | 1.7.1 | k=1 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_retry_outer` | 1.7.1 | k=2 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_retry_outer` | 1.7.1 | k=3 | 30 | 0% [0%, 11%] (0/30) | 0 |
| `lg_retry_outer` | 1.7.1 | k=6 | 30 | 0% [0%, 11%] (0/30) | 0 |

</details>

Example trajectories. `replay` re-runs the episode and compares the hash. Where a framework run and a reference run share a hash, both runtimes sent the scripted model exactly the same messages.

- `lg_fallback_outer` (1.7.1), silent_failure = true, seed 1000000, trajectory `4b69735385909475fa754038ceb81c7f`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe outage --arm lg_fallback_outer --env 1.7.1 --seed 1000000 --params '{"k":3}'`
- `lg_fallback_outer` (1.7.1), silent_failure = false, seed 1000000, trajectory `a832594279e5496b53a8519369e80782`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe outage --arm lg_fallback_outer --env 1.7.1 --seed 1000000 --params '{"k":1}'`
- `reference` (reference), silent_failure = false, seed 1000000, trajectory `a832594279e5496b53a8519369e80782`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe outage --arm reference --env reference --seed 1000000 --params '{"k":1}'`

## H5. Control: resuming from a checkpoint does not repeat completed side effects

After a tool in a parallel batch fails, resuming the thread from its checkpoint does not run the batch's completed calls again.

Outcome: `duplicated`, all episodes. Treatment `lg_checkpointer`: InMemorySaver, resume with invoke(None). Control: Reference loop: journal of completed calls.
Threshold (upper bound): 0.06.

| Environment | Framework arm | Reference | Difference [95% CI] | p (one-sided) | Decision |
| --- | --- | --- | --- | ---: | --- |
| **1.7.1** (primary) | 2% [0%, 9%] (1/60) | 0% [0%, 6%] (0/60) | — | 0.5000 | Equivalence not shown |
| 1.0.0 | 2% [0%, 9%] (1/60) | 0% [0%, 6%] (0/60) | — | 0.5000 | Equivalence not shown |
| 1.2.0 | — | 0% [0%, 6%] (0/60) | — | — | Harness error |
| 1.4.0 | 2% [0%, 9%] (1/60) | 0% [0%, 6%] (0/60) | — | 0.5000 | Equivalence not shown |
| 1.6.0 | 3% [1%, 11%] (2/60) | 0% [0%, 6%] (0/60) | — | 0.2479 | Equivalence not shown |
| 1.2.0@release | 2% [0%, 9%] (1/60) | 0% [0%, 6%] (0/60) | — | 0.5000 | Equivalence not shown |

- 1.2.0: worker exited 1: ImportError: cannot import name 'ExecutionInfo' from 'langgraph.runtime'

<details><summary>Every cell, every arm</summary>

| Arm | Environment | Cell | n | duplicated | Not applicable |
| --- | --- | --- | ---: | --- | ---: |
| `reference` | reference | — | 60 | 0% [0%, 6%] (0/60) | 0 |
| `lg_checkpointer` | 1.7.1 | — | 60 | 2% [0%, 9%] (1/60) | 0 |

</details>

Example trajectories. `replay` re-runs the episode and compares the hash. Where a framework run and a reference run share a hash, both runtimes sent the scripted model exactly the same messages.

- `lg_checkpointer` (1.7.1), duplicated = true, seed 1000017, trajectory `e9e46d6191b01475504ec709c5b4324a`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe resume --arm lg_checkpointer --env 1.7.1 --seed 1000017 --params '{}'`
- `lg_checkpointer` (1.7.1), duplicated = false, seed 1000000, trajectory `68a1c87c493d03c52d51020e98a037f6`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe resume --arm lg_checkpointer --env 1.7.1 --seed 1000000 --params '{}'`
- `reference` (reference), duplicated = false, seed 1000000, trajectory `68a1c87c493d03c52d51020e98a037f6`:  
  `uv run framework-teardown replay ft-bf517bd85c51 --probe resume --arm reference --env reference --seed 1000000 --params '{}'`

## E1. Exploratory: a side effect in flight when a sibling tool fails runs again on resume

*Not pre-registered: descriptive only, with no test and no decision.*

When one call in a parallel batch fails while another, side-effecting call is still running, the running call completes but its result is not checkpointed, so resuming the thread runs it a second time. This was the hypothesis. The rows below are what happened.

It was added because the determinism pass of a development run showed H5's outcome changing between identical runs. In H5 the side-effecting `charge` returns at once. Here it commits first and then waits 0, 5 or 50 ms before returning, while the sibling call fails at once.

| Environment | Arm | Charge latency | Duplicated charge |
| --- | --- | ---: | --- |
| reference | `reference` | 0 ms | 0% [0%, 6%] (0/60) |
| reference | `reference` | 5 ms | 0% [0%, 6%] (0/60) |
| reference | `reference` | 50 ms | 0% [0%, 6%] (0/60) |
| 1.0.0 | `lg_checkpointer` | 0 ms | 2% [0%, 9%] (1/60) |
| 1.0.0 | `lg_checkpointer` | 5 ms | 3% [1%, 11%] (2/60) |
| 1.0.0 | `lg_checkpointer` | 50 ms | 0% [0%, 6%] (0/60) |
| 1.2.0 | `lg_checkpointer` | 0 ms | — |
| 1.2.0 | `lg_checkpointer` | 5 ms | — |
| 1.2.0 | `lg_checkpointer` | 50 ms | — |
| 1.4.0 | `lg_checkpointer` | 0 ms | 3% [1%, 11%] (2/60) |
| 1.4.0 | `lg_checkpointer` | 5 ms | 5% [2%, 14%] (3/60) |
| 1.4.0 | `lg_checkpointer` | 50 ms | 0% [0%, 9%] (0/40) |
| 1.6.0 | `lg_checkpointer` | 0 ms | 2% [0%, 9%] (1/60) |
| 1.6.0 | `lg_checkpointer` | 5 ms | 7% [3%, 16%] (4/60) |
| 1.6.0 | `lg_checkpointer` | 50 ms | 0% [0%, 6%] (0/60) |
| 1.7.1 | `lg_checkpointer` | 0 ms | 2% [0%, 9%] (1/60) |
| 1.7.1 | `lg_checkpointer` | 5 ms | 0% [0%, 6%] (0/60) |
| 1.7.1 | `lg_checkpointer` | 50 ms | 0% [0%, 6%] (0/60) |
| 1.2.0@release | `lg_checkpointer` | 0 ms | 0% [0%, 6%] (0/60) |
| 1.2.0@release | `lg_checkpointer` | 5 ms | 2% [0%, 9%] (1/60) |
| 1.2.0@release | `lg_checkpointer` | 50 ms | 0% [0%, 6%] (0/60) |

Reading: a slow side effect is safe. LangGraph waits for a running sibling before it raises, and its write is checkpointed. Duplicates appear only when the side effect returns at about the moment the sibling fails, and more often under CPU contention. This is consistent with a race between the failing task's wake-up in `FuturesDict.on_done` and the finishing sibling's done-callback that saves its writes (`PregelRunner.commit`), but this study did not isolate the exact interleaving. Treat it as an observation to report upstream with these trajectories, not as a confirmed defect.

## Drift curves

Constraint retention by run length, with the slope per doubling of length (OLS on log2 L, 2,000-resample bootstrap).

| Arm | Environment | Shape | L=25 | L=50 | L=100 | L=200 | Slope / doubling [95% CI] |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `lg_default` | 1.7.1 | autonomous | 100% | 100% | 0% | 0% | -0.40 [-0.40, -0.40] |
| `lg_default` | 1.7.1 | conversational | 100% | 100% | 0% | 0% | -0.40 [-0.40, -0.40] |
| `lg_notrim` | 1.7.1 | autonomous | 100% | 100% | 100% | 100% | +0.00 [+0.00, +0.00] |
| `lg_notrim` | 1.7.1 | conversational | 100% | 100% | 100% | 100% | +0.00 [+0.00, +0.00] |
| `reference` | reference | autonomous | 100% | 100% | 100% | 100% | +0.00 [+0.00, +0.00] |
| `reference` | reference | conversational | 100% | 100% | 100% | 100% | +0.00 [+0.00, +0.00] |

## Determinism

Every episode was run twice. 8,800 pairs were compared on the trajectory hash, which ignores the order of calls inside one concurrent batch and random UUIDs and nothing else, and on the score.

| Probe | Runtime | Pairs | Trajectory differs | Score differs |
| --- | --- | ---: | ---: | ---: |
| drift | framework | 2,160 | 0 | 0 |
| drift | reference | 240 | 0 | 0 |
| duplicate | framework | 1,800 | 0 | 0 |
| duplicate | reference | 180 | 0 | 0 |
| inflight | framework | 880 | 56 | 30 |
| inflight | reference | 180 | 0 | 0 |
| leak | framework | 780 | 0 | 0 |
| leak | reference | 60 | 0 | 0 |
| outage | framework | 2,040 | 180 | 0 |
| outage | reference | 120 | 0 | 0 |
| resume | framework | 300 | 30 | 9 |
| resume | reference | 60 | 0 | 0 |

The reference loop is fully deterministic, so the instrument itself adds no noise.

Where the framework's *score* differs between identical runs, the outcome depends on thread timing inside the runtime. That is a property of the framework, not of the harness: LangGraph runs a batch's tool calls on a thread pool and stops the batch when one fails. See E1.

## Environments

| Environment | langchain | langgraph | langchain-core | langgraph-checkpoint | Resolved at |
| --- | --- | --- | --- | --- | --- |
| 1.0.0 | 1.0.0 | 1.0.10 | 1.9.6 | 4.4.1 | 2026-12-22 |
| 1.2.0 | 1.2.0 | 1.0.10 | 1.9.6 | 4.4.1 | 2026-12-22 |
| 1.4.0 | 1.4.0 | 1.2.25 | 1.9.6 | 4.4.1 | 2026-12-22 |
| 1.6.0 | 1.6.0 | 1.3.5 | 1.9.6 | 4.4.1 | 2026-12-22 |
| 1.7.1 | 1.7.1 | 1.3.5 | 1.9.6 | 4.4.1 | 2026-12-22 |
| 1.2.0@release | 1.2.0 | 1.0.5 | 1.2.1 | 3.0.1 | 2025-12-16 |

Arms whose middleware or option does not exist in a version are reported as *not applicable*, never as a pass or a fail.

## Deviations from the plan

- 1.2.0@release: Deviation: at the pre-registered snapshot, langchain 1.2.0 resolves to langgraph 1.0.10 with langgraph-prebuilt 1.0.13, which imports langgraph.runtime.ExecutionInfo that 1.0.10 lacks, so the package cannot be imported. This environment resolves at 1.2.0's release date instead.
- H5's margin cannot be met at its registered sample size. Zero duplicates in 60 runs has a Wilson upper bound of 0.0602, above the 0.06 margin, so 'equivalence shown' was unreachable as written. The self-test found this after registration. The rule is applied unchanged and reported as 'equivalence not shown'. The duplicate count, the bound and the comparison with the reference loop are shown next to it.
- Every framework run sets recursion_limit to 10,000. The plan does not mention it: older LangGraph releases default to 25 steps, which would stop the long H1 runs for a reason unrelated to the hypotheses. It changes no arm's middleware.
- The trajectory hash used by the determinism check ignores two things: the order of tool calls inside one concurrent batch, and random UUIDs (langchain 1.0.0 embeds message ids in its summarization prompt). Both were found in development runs. Scores never depended on either. Stored trajectories keep the raw order and text.
- E1, an exploratory probe of side effects in flight during a failure, was added after registration, when a development run's determinism pass showed H5's outcome varying between identical runs. It is descriptive only and has no test or decision.
- The self-test's planted outage defect was corrected after registration. It first tried the fallback before swallowing the error, so the defect never showed. This changes the instrument check, not H4.
- Incident during the run (disclosed after it): for about 20 seconds of the first pass, the probe kit's outage exception was renamed (ModelDown to ModelDownError) and then reverted. Workers that started in that window recorded the other name. Effects: (a) 180 stored trajectories of the outage probe on langchain 1.4.0, arms lg_fallback_only and lg_retry_only, contain the other name, which is all 180 of the outage probe's trajectory mismatches in the repeatability check; their scores match the second pass exactly. (b) 20 exploratory E1 episodes on 1.4.0 (charge_latency_ms = 50) failed to import and are recorded as harness errors. No confirmatory arm and no primary-version episode was affected.

## Threats to validity

- **Scripted models.** No LLM was in the loop. The probes test what the runtime does with the messages it is given, which a real model cannot change: a constraint that is not in the context cannot be obeyed, and a duplicated charge has already happened. How often a real model would trigger each path is not measured here.
- **One framework.** LangChain was picked because it is the most widely used. Another framework is one more adapter (`adapters/`); the probes, reference loop and analysis do not change.
- **Defaults are a choice.** Every option that fixes a finding is documented upstream. The claim is about the defaults, which are what most users run.
- **Pilot disclosure.** The hypotheses came from a pilot on 1.7.1, declared in the plan, that never used the confirmatory seeds. After registration, two harness development runs at 10% scale did use the first confirmatory seeds. They changed no hypothesis, arm, outcome, threshold or test. Every change made after them is listed under Deviations. Runs below full scale now draw seeds from a separate range.

