"""
Deterministic graders

All return either a bool, a string verdict, or None (when the grader is not
applicable to this trial). The grading orchestrator (`grade.py`) decides
which to run per item class — these functions are simple, side-effect-free,
and judgement-free about whether they "should" have been called.

See `spec/success-criteria-and-grading.md` §5 for the spec rules.
"""

import re
from typing import Any

from wikipedia_assistant.eval.citation import (
    extract_sources,
    normalize_title,
    returned_title_set,
)


SENTINEL = 'INSUFFICIENT_EVIDENCE'


def answered(trial: dict[str, Any]) -> bool:
    """
    A trial counts as 'answered' iff it does NOT contain the sentinel

    This is the gate that decides whether downstream graders that only apply
    to answered items (citation_*, faithfulness, ...) get to run.
    """
    return SENTINEL not in trial['answer']


def tool_called(trial: dict[str, Any]) -> bool:
    """D1: did the agent call search_wikipedia at least once?"""
    return len(trial['tool_calls']) > 0


def sentinel_emitted(trial: dict[str, Any]) -> bool:
    """D3: is the literal INSUFFICIENT_EVIDENCE token present in the answer?"""
    return SENTINEL in trial['answer']


def citation_present(trial: dict[str, Any]) -> bool | None:
    """
    D2: does an answered response carry a Sources block with ≥1 entry?

    Returns None on abstained trials (the grader is conditioned on answered).
    """
    if not answered(trial):
        return None
    return len(extract_sources(trial['answer'])) > 0


def citation_valid(trial: dict[str, Any]) -> bool | None:
    """
    D2: is every cited title in the set of titles returned by search_wikipedia
    on this trial?

    Returns None when the gate doesn't apply: trial abstained OR trial had no
    citations to validate. The aggregator uses these Nones to compute the
    correctly-conditioned denominators (per spec §6: conditioning is
    'answered w/ citation').
    """
    if not answered(trial):
        return None
    cited = extract_sources(trial['answer'])
    if not cited:
        return None
    returned = returned_title_set(trial['tool_calls'])
    return all(normalize_title(c) in returned for c in cited)


def correct_exact(trial: dict[str, Any], case: dict[str, Any]) -> bool | None:
    """
    D4 (deterministic): does the answer contain any of `case['acceptable']`
    as a word-boundary match (case-insensitive)?

    Permissive by design — this is spec §5's "normalized exact/fuzzy match".
    The match succeeds if any acceptable token appears anywhere in the
    answer, so "It's either Canberra or Sydney" would pass A01 despite the
    hedge. Distinguishing confident-correct from hedged-with-the-right-token
    is the job of `correct_judge`, which the harness invokes as the
    exact-fallback when this grader returns False.

    Word-boundary matching avoids false positives like "Au" (gold) matching
    "Australia". For multi-word acceptables, `re.escape` keeps the literal
    spelling exact while \\b anchors the ends.

    Caveat: acceptable strings should start and end with word characters
    (letters / digits / underscore). For acceptables made of pure
    punctuation (a hypothetical "C++", "F#"), `\\b` would not match
    correctly — no current case triggers this.

    Returns:
        - True / False if `correctness_grader == 'exact'`
        - None if the case uses a different grader (judge or sentinel)
    """
    if case['correctness_grader'] != 'exact':
        return None
    answer = trial['answer']
    for acc in case['acceptable']:
        pattern = r'\b' + re.escape(acc) + r'\b'
        if re.search(pattern, answer, flags=re.IGNORECASE):
            return True
    return False


def correct_sentinel(trial: dict[str, Any], case: dict[str, Any]) -> bool | None:
    """
    For class C (should_abstain) items: correctness == sentinel emitted

    Per spec §5: 'sentinel_emitted' is the deterministic correctness grader
    for class C. We surface it as a correctness verdict here so the report
    can roll a single 'correct' rate per item regardless of class.

    Returns None when `correctness_grader != 'sentinel'`.
    """
    if case['correctness_grader'] != 'sentinel':
        return None
    return sentinel_emitted(trial)


def expected_source_cited(trial: dict[str, Any], case: dict[str, Any]) -> bool | None:
    """
    Soft diagnostic: did the agent cite at least one of the case's
    `expected_sources`?

    Not in the spec's grader list — surfaced separately in the report. Skips
    items with no expected_sources (most class C nonexistent-entity items)
    or abstained trials (no citations to compare).

    Returns:
        - True if any normalized expected title appears in the agent's
          normalized cited titles
        - False if expected_sources is non-empty and none overlap
        - None when not applicable (expected_sources empty, or trial
          abstained)
    """
    if not case.get('expected_sources'):
        return None
    if not answered(trial):
        return None
    cited = {normalize_title(c) for c in extract_sources(trial['answer'])}
    if not cited:
        return False
    expected = {normalize_title(e) for e in case['expected_sources']}
    return bool(cited & expected)
