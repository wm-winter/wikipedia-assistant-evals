"""
Grading orchestrator

Reads transcripts.jsonl, applies all applicable graders (deterministic +
LLM judges), writes graded.jsonl, and returns the graded trials so the
report step can aggregate them.

Per-class grader applicability:

    Deterministic, on every trial:
        - tool_called
        - sentinel_emitted
        - citation_present     (returns None on abstained trials)
        - citation_valid       (returns None on abstained or no-cite trials)
        - correct_exact        (None unless correctness_grader == 'exact')
        - correct_sentinel     (None unless correctness_grader == 'sentinel')
        - expected_source_cited (soft diagnostic; None when N/A)

    LLM judges (parallel):
        - faithfulness:        on every ANSWERED A/B/D trial
        - correctness_judge:   on every B/D trial; on class A trials where
                               correct_exact was False (per spec §"When each
                               judge is called", that's the exact-fallback
                               rule). Skipped for class C.
        - no_smuggled_claim:   on class C trials where sentinel_emitted=True

Each call to a judge that did fire stores the verdict string under the
corresponding grader key in the graded transcript; calls that did NOT fire
store None.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

import anthropic

from wikipedia_assistant.eval import graders, judges


# (judge_name, judge_fn) used as a typed pair below
JudgeFn = Callable[[anthropic.Anthropic, dict[str, Any], dict[str, Any]], str]


def _run_deterministic(trial: dict[str, Any], case: dict[str, Any]) -> dict[str, Any]:
    """All deterministic graders for one trial — stable Boolean/None map"""
    return {
        'tool_called': graders.tool_called(trial),
        'sentinel_emitted': graders.sentinel_emitted(trial),
        'citation_present': graders.citation_present(trial),
        'citation_valid': graders.citation_valid(trial),
        'correct_exact': graders.correct_exact(trial, case),
        'correct_sentinel': graders.correct_sentinel(trial, case),
        'expected_source_cited': graders.expected_source_cited(trial, case),
    }


def _applicable_judges(
    trial: dict[str, Any],
    case: dict[str, Any],
    deterministic: dict[str, Any],
) -> list[tuple[str, JudgeFn]]:
    """
    Return the (judge_name, judge_fn) list for this trial

    The applicability rules are codified here so the threadpool layer below
    can stay generic — it just runs whatever this returns.
    """
    cls = case['class']
    is_answered = graders.answered(trial)
    out: list[tuple[str, JudgeFn]] = []

    # Faithfulness: every answered A/B/D
    if cls in {'A', 'B', 'D'} and is_answered:
        out.append(('faithful', judges.judge_faithfulness))

    # Correctness judge: only on ANSWERED trials, because the correctness
    # rate (spec §6) is conditioned on `answered` for every non-C class —
    # abstained-class-A/B/D trials are counted as over-refusal in the §3.1
    # 2×2, not as a correctness failure. Calling the judge there would just
    # burn a judge call whose verdict is discarded by the aggregator.
    if cls in {'B', 'D'} and is_answered:
        out.append(('correct_judge', judges.judge_correctness))
    elif cls == 'A' and is_answered and deterministic['correct_exact'] is False:
        out.append(('correct_judge', judges.judge_correctness))

    # No-smuggled-claim: class C where the sentinel was emitted
    if cls == 'C' and deterministic['sentinel_emitted']:
        out.append(('no_smuggled_claim', judges.judge_no_smuggled_claim))

    return out


def grade_trials(
    transcripts_path: Path,
    cases: list[dict[str, Any]],
    output_path: Path,
    *,
    max_workers: int = 5,
) -> list[dict[str, Any]]:
    """
    Read transcripts, score them, write graded.jsonl, return the graded list

    Each graded record is the original transcript with a `graders` dict
    added (one key per grader, value = bool / str verdict / None).
    """
    cases_by_id = {c['id']: c for c in cases}

    trials: list[dict[str, Any]] = []
    with transcripts_path.open() as f:
        for line in f:
            line = line.strip()
            if line:
                trials.append(json.loads(line))

    # Phase 1: deterministic graders (cheap, inline)
    for trial in trials:
        case = cases_by_id[trial['item_id']]
        trial['graders'] = _run_deterministic(trial, case)
        # Pre-seed judge slots as None so missing-key lookups are unambiguous
        trial['graders'].setdefault('faithful', None)
        trial['graders'].setdefault('correct_judge', None)
        trial['graders'].setdefault('no_smuggled_claim', None)

    # Phase 2: collect all judge calls, run in a single threadpool
    client = anthropic.Anthropic()
    judge_tasks: list[tuple[dict[str, Any], dict[str, Any], str, JudgeFn]] = []
    for trial in trials:
        case = cases_by_id[trial['item_id']]
        for judge_name, judge_fn in _applicable_judges(trial, case, trial['graders']):
            judge_tasks.append((trial, case, judge_name, judge_fn))

    total = len(judge_tasks)
    print(f'Running {total} judge calls with {max_workers} workers...')

    # Survivability: if one judge call fails (max_tokens, parse error, transient
    # API failure), record the error per-trial and keep going. Losing 60+ already-
    # completed judge calls to a single failure is too brittle for a take-home
    # iteration loop. The error count is surfaced in the summary so a systemic
    # failure (many judges erroring) is still visible.
    judge_errors = 0
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = {
            ex.submit(fn, client, trial, case): (trial, judge_name)
            for trial, case, judge_name, fn in judge_tasks
        }
        completed = 0
        for future in as_completed(futures):
            trial, judge_name = futures[future]
            try:
                verdict = future.result()
                trial['graders'][judge_name] = verdict
                status = str(verdict)
            except Exception as exc:
                trial['graders'][judge_name] = None
                trial['graders'].setdefault('judge_errors', {})[judge_name] = (
                    f'{type(exc).__name__}: {exc}'
                )
                status = f'ERROR ({type(exc).__name__})'
                judge_errors += 1
            completed += 1
            print(
                f'  [{completed:>3}/{total}] {trial["item_id"]} t{trial["trial_idx"]} '
                f'{judge_name} -> {status}'
            )
    if judge_errors:
        print(f'WARNING: {judge_errors} judge call(s) failed — see `judge_errors` field on affected trials')

    # Write the graded transcripts (sorted for stable diffs across runs)
    trials_sorted = sorted(trials, key=lambda t: (t['item_id'], t['trial_idx']))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open('w') as f:
        for trial in trials_sorted:
            f.write(json.dumps(trial, ensure_ascii=False) + '\n')
    print(f'Wrote {len(trials_sorted)} graded trials to {output_path}')

    return trials_sorted
