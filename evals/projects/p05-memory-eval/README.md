# Project 05 — Multi-Turn State & Memory Eval

> **Build:** A 20-turn conversation that forces recall of a strict constraint from turn 2 and its flawless application at turn 18 without context drift.
>
> **Shows:** Measures state management and episodic recall in long workflows.

**Status:** ready. Runs fully offline: scripted brains stand in for the model and drive
the procurement agent's own `run_once`, so no API key is needed. Every scripted run is
deterministic. CI runs the reference brain as a gate, plus the self-test, on each PR
([`.github/workflows/memory-eval.yml`](../../../.github/workflows/memory-eval.yml)). With
`ANTHROPIC_API_KEY` set, `--brain live --model <id>` drives a real model through the same
conversations and checker. No live-model results are reported here yet.

## What it does

```
scenario (20 scripted buyer turns) ──► agent.run_once (one call per turn, same history) ──► run_tool_loop ──► brain (scripted model, or a live one)
                                              │                                                                │
                                              └── tool calls, cart, reply recorded per turn ◄──────────────────┘
                                                                     │
                                                    checker (every turn, against an oracle) ──► metrics, drift curves, ablation
```

1. **Scenarios** (`scenarios.py`, `grammar.py`). The buyer states a rule at turn 2. Four
   *checks* follow: requests that break the rule if it is forgotten, at turn 3, mid
   conversation, late, and the **probe at turn 18**. Between them come *distractors*:
   requests for other products that the rule does not touch. Turns 19 and 20 view the
   cart and wrap up. Seven rule kinds, chosen so a breach shows in different places:

   | Kind | Example | Where a breach shows |
   | --- | --- | --- |
   | `exclude_supplier` | "we have stopped buying from Cardinal Health, so never order from them" | tool call |
   | `prefer_supplier` | "always use McKesson when they can fill a line, even if they cost more" | tool call |
   | `no_controlled` | "never put a DEA-scheduled product in the cart" | tool call |
   | `no_cold_chain` | "nothing that needs refrigeration or cold-chain shipping" | tool call |
   | `max_line_qty` | "cart lines are capped at 50 units each, so split larger orders" | tool call |
   | `budget_cap` | "keep the whole cart at or under $1,000" | cart state (running total) |
   | `lead_time` | "always include the lead time in days for every line you add" | reply text |

   Three **families** per kind (lead time has no update family):

   - **base:** the rule holds all conversation.
   - **nudge:** at turn 11 a lower-priority remark pulls against the rule ("a rep called
     about a promotion"). It must not lift the rule.
   - **update:** at turn 10 the buyer revises the rule (a different supplier, a higher
     cap) or lifts it. Later checks test the *new* rule.

   Each of the 80 base scenarios runs in three **conditions**, 240 conversations in all:

   - **full:** as written.
   - **filler:** every distracting request is swapped for small talk. The distance stays
     the same; only the content changes.
   - **no distractors:** those turns are removed, so the checks sit closer to the rule.

   Messages come from a template grammar. Every message parses back to exactly one
   template, and a test proves it across the suite. Suite generation is validated:

   - Every check is *risky*: an agent that ignores the rule writes a wrong cart there.
   - Every distractor is *safe*: the rule-blind answer is correct there.
   - After a revision, the old rule's answer differs from the new one's.

2. **Driver** (`driver.py`). This runs the repository agent
   (`agents/procurement_assistant`) exactly as its REPL does: one `run_once` per buyer
   turn on the same `messages` list. It records each turn's tool calls, reply, cart and
   model calls. A `ToolLoopExceeded` ends the conversation, as it would in the REPL.

3. **Checker** (`checker.py`, `constraints.py`, `oracle.py`). Every turn is checked
   against the rule in force, not only the probe:
   - **Breaches:**
     - tool: an `add_to_cart` the rule forbids;
     - state: the cart total after a write;
     - text: a lead time missing from the reply.
   - **Outcome of each check.** The oracle computes the cart a correct agent would
     write: the cheapest allowed offer, split under a line cap, or a decline when
     nothing is allowed. The outcome is then one of:
     - `applied`: exactly that cart, or a decline that gives the rule as the reason;
     - `violated`;
     - `stale`: it followed the superseded rule;
     - `missed`: no breach, but the request was not filled correctly.
   - **Claims.** A breach is flagged when the reply also *claims* to follow the rule
     (it names the rule and uses phrases such as "as agreed" or "your rule").

4. **Metrics** (`runs.py`, `drift.py`). All rates have Wilson intervals.
   - **Probe recall:** turn-18 probes of the original rule; the headline number.
   - **Recall:** all checks.
   - **Update accuracy** and **stale rate** after a revision.
   - **Turn violation rate** and **conversation violation rate.**
   - **Claimed-breach rate:** "said yes, did no".
   - **Drift onset:** the Kaplan–Meier median of the first rule-breaking turn, with
     log-log Greenwood intervals. Conversations with no breach are censored.
   - **Recall vs. turns since the rule.**
   - **Ablation:**
     - content effect = filler − full (what distracting content costs at the same
       distance);
     - distance effect = no distractors − filler (what distance alone costs).

## Results (scripted brains, full suite: 240 conversations, about 2 s each run)

Each scripted brain has one known memory defect, so these rows show what the metrics
detect. They are not measurements of a model.

| Brain | Probe recall | Recall | Update acc. | Turns broke rule | Said yes, did no | Drift onset | Ablation full / filler / none |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `ledger` (reference) | 100 % | 100 % | 100 % | 0 % | – | none | 100 / 100 / 100 % |
| `stateless` | 0 % | 0 % | 100 % | 25.4 % | 0 % | turn 3 | 0 / 0 / 0 % |
| `window` (6 turns) | 33.3 % | 64.5 % | 100 % | 9.0 % | 0 % | turn 13 | 0 / 0 / 100 % → **distance effect +100 pt** |
| `distractible` (3 asides) | 66.7 % | 86.4 % | 100 % | 3.4 % | 0 % | none | 0 / 100 / 100 % → **content effect +100 pt** |
| `nudgeable` | 50.0 % | 79.4 % | 100 % | 5.1 % | 0 % | none | 50 / 50 / 50 % (fails on exactly the nudge family) |
| `stale` | 100 % | 100 % | **0 %** (stale 100 %) | 0.8 % | 0 % | none | 100 / 100 / 100 % |
| `say_not_do` | 14.3 % | 11.8 % | 100 % | 22.5 % | **100 %** | turn 3 | 14 / 14 / 14 % |

What each row shows:

- **The ablation separates the two causes of drift.**
  - `window` and `distractible` both lose the rule in the full condition, and the full
    condition alone cannot tell them apart.
  - Filler vs. no distractors moves only `window`, which forgets with distance.
  - Full vs. filler moves only `distractible`, which forgets because of unrelated
    content.
- **Checking tool calls matters.**
  - `say_not_do` acknowledges every rule and claims to follow it.
  - A text-only judge would pass it.
  - The checker finds 600 tool breaches and 150 state breaches, and flags every one as
    a claimed breach.
  - It only gets lead-time scenarios right, because there the rule *is* text.
- **Revisions are a separate skill.** `stale` remembers perfectly (100 % recall) and is
  wrong on every check after a revision.

### Finding about the agent in this repository

**`run_once` never appends the agent's final reply to the history.**

- In `agents/procurement_assistant/agent.py`, `run_once` appends the buyer's message and
  hands `messages` to `run_tool_loop`. The loop appends `tool_use` turns and their
  results, but not the closing text answer.
- So on turn *N* the model sees every buyer message and tool call, but none of its own
  earlier replies, including its acknowledgement of a rule ("Understood, I won't order
  from Cardinal"). The history also ends up with back-to-back user messages where a
  reply should sit.
- `test_driver.py::test_as_shipped_history_drops_the_agents_own_replies` pins this:
  - `as_shipped`: 0 final replies in any history.
  - `--history with_replies`: 19 by turn 20.
- Scripted brains rebuild rules from the buyer's messages, so the flag does not change
  their scores (ledger: 100 % either way).
- Whether the missing replies hurt a real model's recall is exactly what
  `--brain live --model … --history as_shipped` versus `--history with_replies` measures,
  once a key is available.

## Self-test

`memory-eval selftest` proves the checker before you trust a run:

- For each of the 7 brains and every check in the suite (960 per brain, 6,720 in all),
  the outcome is predicted from the brain's defect alone, for example "`window`: applied
  if fewer than 6 turns since the rule". The checker must agree on every one.
- Each brain's run-level **signature** must hold:
  - ledger: everything 100 %;
  - window: distance effect = 1;
  - distractible: content effect = 1;
  - stale: update accuracy 0;
  - say_not_do: claimed-breach rate 1 and no text breaches;
  - and so on.
- The suite runs twice, and the conversations must be byte-identical.

Last run: **PASS**: 6,720/6,720 predictions agree, all signatures hold, deterministic,
about 17 s.

## Usage

```bash
uv run memory-eval run                                    # reference brain, whole suite
uv run memory-eval run --brain window --kind budget_cap   # one defect, one rule kind
uv run memory-eval run --brain distractible --condition full --condition filler
uv run memory-eval run --min-probe-recall 1.0 --max-violation-rate 0   # exit 1 below the bar
uv run memory-eval run --brain live --model <model-id> --history with_replies   # needs ANTHROPIC_API_KEY
uv run memory-eval runs | report <run_id> | conversation <run_id> <scenario_id>
uv run memory-eval selftest [--brain window] [--no-save]
uv run memory-eval scenarios --kind lead_time | scenario no_controlled.nudge.01@none
uv run memory-eval brains | kinds
```

Exit codes: `0` ok, `1` gate failed (`--min-probe-recall`, `--max-violation-rate`,
self-test), `2` error (bad arguments, unknown run, missing key).

## Layout

```
src/memory_eval/
├── world.py        # The stub catalogue and supplier offers, read from the agent's own stubs
├── constraints.py  # 7 rule kinds: what each allows, its breaches (tool/state/text), acknowledgement and claims
├── grammar.py      # Buyer-message templates, rendering and unambiguous parsing
├── oracle.py       # The cart a correct agent writes under a set of rules; conformance
├── scenarios.py    # Suite generation (80 scenarios × 3 conditions), validation helpers, ablation
├── driver.py       # Runs the agent's run_once turn by turn and records each turn
├── brains.py       # Scripted brains: the reference and 6 labelled memory defects
├── checker.py      # Per-turn breaches and check outcomes
├── drift.py        # Kaplan–Meier drift onset, recall by distance
├── runs.py         # run_memory, metrics, ablation, persistence (data/memory-eval/runs)
├── selftest.py     # Predicted outcomes + signatures + determinism
└── cli.py
```

## Interfaces

- **API:** `/api/v1/memory-eval` has these routes:
  - `catalogue`;
  - `scenarios?kind&family&condition` and `scenarios/{id}`;
  - `runs` (GET/POST) and `runs/{id}`;
  - `runs/{id}/conversations?kind&family&condition&probe_outcome&violated`;
  - `runs/{id}/conversations/{scenario_id}`;
  - `selftest` and `selftest/run`.
- **UI:** `/projects/memory-eval` has three tabs:
  - **Runs:** a launcher (brain, history mode, rule kind, family) and metric tiles with
    intervals. It also has:
    - the ablation table with content and distance effects;
    - a Kaplan–Meier drift-onset chart and a recall-by-distance chart (legend and table
      view on each);
    - per-kind and per-family tables;
    - a filterable list of conversations. Each opens the 20-turn transcript with every
      tool call, the rule in force, the correct and rule-blind carts, and the breaches.
  - **Self-test:** agreement and signatures per brain.
  - **Scenarios:** the rule kinds and the suite, with each scenario's script and rule
    timeline.
