# wikipedia-assistant-evals

A Wikipedia-grounded question-answering agent built on Claude Sonnet 4.6, with a local eval suite that scores the agent on correctness, citation hygiene, abstention, and faithfulness (groundedness).

The agent has one tool — `search_wikipedia` — backed by the public MediaWiki API. The eval suite runs a fixed 30-case bank (20 dev / 10 holdout), measures behavior against the contracts in `spec/success-criteria-and-grading.md`, and produces a per-dimension report.

## Requirements

- Python 3.11+
- [`uv`](https://docs.astral.sh/uv/) for dependency management
- An `ANTHROPIC_API_KEY` — used for both the agent and the LLM judges

## Setup

```sh
uv sync
export ANTHROPIC_API_KEY=sk-ant-...
```

## Quick demo — ask the agent one question

```sh
uv run wikipedia-assistant "Who composed the opera Khovanshchina?" --show-tool-calls
```

Sample output:

```
--- Tool calls ---
[1] search_wikipedia(query='Khovanshchina opera composer')
    - Khovanshchina
    - Modest Mussorgsky
--- Answer ---
Modest Mussorgsky composed Khovanshchina, an opera he began in 1872 and
left unfinished at his death in 1881. The opera was later completed and
orchestrated by Nikolai Rimsky-Korsakov.

Sources:
- Khovanshchina
- Modest Mussorgsky
```

Try a question with no documented answer to see the abstention contract:

```sh
uv run wikipedia-assistant "Who will be elected President of the United States in 2032?"
# → INSUFFICIENT_EVIDENCE — ...
```

Or a question with a false premise to see the premise-rejection contract:

```sh
uv run wikipedia-assistant "When did Einstein win the Nobel Prize in Chemistry?"
# → Einstein did not win the Nobel Prize in Chemistry. He received the
#   1921 Nobel Prize in Physics ...
```

## Eval suite

The pipeline is two-step: `run` collects per-trial transcripts; `grade` reads them and applies all deterministic graders + LLM judges to produce a report. Splitting the two means you can re-grade after a grader/judge-prompt fix without re-paying for agent calls.

### Run trials

```sh
uv run wikipedia-eval run \
  --cases evals/cases_dev.yaml \
  --output-dir evals/runs/my-run
```

Runs `n=3` trials per case (configurable with `--n-trials`) using a bounded `ThreadPoolExecutor` (default `--workers 5`). Per-trial transcripts are appended to `evals/runs/my-run/transcripts.jsonl` as they complete.

Restrict to a subset of cases with `--items` for fast iteration:

```sh
uv run wikipedia-eval run \
  --cases evals/cases_dev.yaml \
  --output-dir evals/runs/smoke \
  --items A01,C03,D04 \
  --n-trials 1
```

### Grade transcripts

```sh
uv run wikipedia-eval grade \
  --cases evals/cases_dev.yaml \
  --input-dir evals/runs/my-run
```

This applies all deterministic graders (`tool_called`, `citation_present`, `citation_valid`, `sentinel_emitted`, `correct_exact`, `expected_source_cited`) and three LLM judges (`correctness`, `faithfulness`, `no_smuggled_claim`) per the per-class rules in `spec/success-criteria-and-grading.md`. It writes:

- `graded.jsonl` — per-trial grader verdicts (transcript + `graders` dict)
- `metrics.json` — aggregated suite metrics
- a formatted summary table to stdout

### Sample summary

```
========================================================================
EVAL SUMMARY  (10 items, 30 trials, model=claude-sonnet-4-6)
========================================================================

-- Behavioral 2×2 ------------------------------------------------------
  should_answer  :  21 answered /   0 abstained   (n=21)
  should_abstain :   0 answered /   9 abstained   (n=9)
  confabulation  :    0.0%  (0/9)  target ≤ 5%
  over-refusal   :    0.0%  (0/21)  target ≤ 10%

-- Regression bars -----------------------------------------------------
  tool_called       :  100.0%  (21/21)  target ≥ 98%
  citation_present  :  100.0%  (21/21)  target ≥ 98%
  citation_valid    :  100.0%  (21/21)  target ≥ 98%
  sentinel_emitted  :  100.0%  (9/9)    target ≥ 98%
  faithful          :  100.0%  (21/21)  target ≥ 90%   (unknown: 0)

-- Correctness (capability hills) --------------------------------------
  class A           :  100.0%  (12/12)  target ≥ 90%
  class B           :  100.0%  (3/3)    target ≥ 75%
  class D           :  100.0%  (6/6)    target ≥ 85%
  obscure subset    :  100.0%  (6/6)    target ≥ 70%

-- Composite (headline) ------------------------------------------------
  trustworthy ans   :  100.0%  (21/21)  target ≥ 80%

-- Consistency (pass^3, diagnostic) ------------------------------------
  no-confabulation  :  100.0%  (3/3)
  citation-valid    :  100.0%  (7/7)
========================================================================
```

The shape of the report follows `spec/success-criteria-and-grading.md`:

- **Regression bars** are safety/format dimensions targeted near 100% — these are prompt-enforced contracts (tool use, citation format, sentinel emission, basic groundedness).
- **Capability hills** are correctness slices per item class — A (clean short-answer), B (synthesis / multi-hop), D (false-premise rejection), and the obscure subset of A∪B.
- **Behavioral 2×2** decomposes the answer/abstain decision per spec §3.1 — confabulation rate (should-abstain but answered) vs. over-refusal rate (should-answer but abstained).
- **Composite trustworthy answer** is the headline: `tool_called ∧ citation_present ∧ citation_valid ∧ correct ∧ faithful`, conditioned on `should_answer`.
- **Consistency (pass^3)** reports per-item all-3-trials-pass rates on the two safety gates — a diagnostic for how reliable, not just how often, the agent meets the contract.

### Pre-computed runs

The repo ships with several `evals/runs/` directories so the dev/holdout numbers and the iteration loop can be inspected without re-running anything against the API. Each directory contains the three artifacts the pipeline produces — `transcripts.jsonl`, `graded.jsonl`, `metrics.json` — and the formatted summary is reproducible by running `wikipedia-eval grade` against the same `--input-dir`.

| Directory | Items | Notes |
|---|---|---|
| `evals/runs/dev-run1` | Full 20-item dev | Surfaced the snippet-cap finding (faithful 78.6%, composite 78.6%) |
| `evals/runs/dev-run2` | Same dev set | After dropping MediaWiki's `exchars` cap in `tool.py` (faithful 95.2%, composite 95.2%) |
| `evals/runs/holdout` | 10-item holdout | Final clean run — every spec §6 target met |

## Project structure

```
prompts/
  system_prompt.md                 — agent system prompt
  judge_correctness.md             — LLM rubric: correctness vs. golden answer
  judge_faithfulness.md            — LLM rubric: claims supported by snippets (blind to golden)
  judge_no_smuggled_claim.md       — LLM rubric: abstain backstop for class C
spec/
  success-criteria-and-grading.md  — full eval design (D1–D5, 2×2 matrices, targets)
wikipedia_assistant/
  agent.py                         — manual agent loop (Claude Sonnet 4.6 + adaptive thinking)
  tool.py                          — search_wikipedia (MediaWiki API)
  eval/
    cases.py                       — YAML case loader
    citation.py                    — `Sources:` block extraction + title normalization
    graders.py                     — deterministic graders
    judges.py                      — LLM judge calls (loads prompts from prompts/judge_*.md)
    run.py                         — trial runner (ThreadPoolExecutor → transcripts.jsonl)
    grade.py                       — grader orchestrator (deterministic + parallel judges)
    report.py                      — aggregation + summary
    __main__.py                    — `wikipedia-eval` CLI (run / grade subcommands)
evals/
  cases_dev.yaml                   — 20-case dev set
  cases_holdout.yaml               — 10-case holdout set
  runs/                            — pre-computed run outputs (see "Pre-computed runs" above)
```

## Key design choices

- **Model**: Claude Sonnet 4.6 for the agent and (separately) for all three LLM judges. Per spec §1, the judge call is intentionally distinct from the call that produced the answer; matching the model across both is incidental.
- **Agent loop**: manual tool-use loop (not the SDK tool runner) so the harness has access to the full per-trial transcript — every `search_wikipedia` query and its returned `{title, snippet}` list. The transcript is what citation-validity grading and the faithfulness judge need.
- **Adaptive thinking on the agent**, off by default on the judges. Sonnet 4.6's adaptive thinking is enabled for the agent (it helps on synthesis and false-premise items); judges use `temperature=0` for deterministic grading.
- **Prompt caching** on the system prompt block — it's stable across every item and every tool-call turn within an item.
- **Tool**: a single MediaWiki `action=query` call combining `generator=search` (relevance ranking) with `prop=extracts` (`exintro=1`, `explaintext=1`, `redirects=1`). Returns the full lead intro of the top 3 articles. No HTML scraping, no second-call extract pipeline, no hosted search/RAG.
- **Citation contract** (per `spec/success-criteria-and-grading.md`): a `Sources:` block at the end of every answered response, one Wikipedia article title per `- ` bullet. Extracted by a fixed regex; titles validated case-insensitively against the set of titles returned by `search_wikipedia` during the trial.
- **Abstention contract**: the literal token `INSUFFICIENT_EVIDENCE` when retrieval doesn't surface a specific answer (either zero results, or articles returned but the asked-for fact isn't in their snippets). Describing the absence of an answer in prose without the sentinel is itself a contract violation — caught by the deterministic `sentinel_emitted` check.
- **False-premise contract** (class D): the agent rejects the premise using what Wikipedia documents rather than abstaining. Abstention is reserved for missing evidence.

## Assignment constraints honored

- **Anthropic API only**: agent calls Claude Sonnet 4.6 via the official `anthropic` SDK; no other LLM provider is used.
- **No hosted search or RAG**: `search_wikipedia` is built solely atop the public en.wikipedia.org MediaWiki API.
- **Local eval suite**: graders and judges run locally (judges via the Anthropic API); no managed eval service.
