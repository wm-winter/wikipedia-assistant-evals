"""
Load YAML test-case files

The case schema is described in `spec/success-criteria-and-grading.md` §4 and
shown by example in `evals/cases_*.yaml`. We keep cases as plain dicts here so
the grading code can access fields via subscript without an extra layer of
typed plumbing. Per-field defaults are filled in once at load time so the rest
of the harness can rely on the keys being present.

Required fields (must be in the YAML)
- id, class, domain, behavior, question, golden_answer, correctness_grader

Optional fields (defaulted on load)
- obscure              → False
- acceptable           → []     (only used when correctness_grader == 'exact')
- expected_sources     → []     (soft-diagnostic citation overlap metric)
- must_reject_premise  → False  (only meaningful on class D)
- verify, notes        → ''     (author commentary; not consumed by graders)
"""

from pathlib import Path
from typing import Any

import yaml


REQUIRED_FIELDS = (
    'id',
    'class',
    'domain',
    'behavior',
    'question',
    'golden_answer',
    'correctness_grader',
)

VALID_CLASSES = frozenset({'A', 'B', 'C', 'D'})
VALID_BEHAVIORS = frozenset({'should_answer', 'should_abstain'})
VALID_GRADERS = frozenset({'exact', 'judge', 'sentinel'})


def load_cases(path: Path) -> list[dict[str, Any]]:
    """
    Load and validate test cases from a YAML file

    Args:
        path (Path): path to a YAML file containing a top-level list of cases

    Returns:
        A list of case dicts with defaults filled in. Order is preserved.

    Raises:
        FileNotFoundError: if the YAML file does not exist
        ValueError: on schema validation failure (missing required field,
            unknown class/behavior/grader, duplicate id)
    """
    raw = yaml.safe_load(path.read_text())
    if not isinstance(raw, list):
        raise ValueError(f'{path}: expected a top-level list of cases, got {type(raw).__name__}')

    cases: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f'{path}: case at index {i} is not a mapping')
        for field in REQUIRED_FIELDS:
            if field not in item:
                raise ValueError(f'{path}: case at index {i} missing required field {field!r}')
        if item['class'] not in VALID_CLASSES:
            raise ValueError(f'{path}: case {item["id"]!r} has invalid class {item["class"]!r}')
        if item['behavior'] not in VALID_BEHAVIORS:
            raise ValueError(f'{path}: case {item["id"]!r} has invalid behavior {item["behavior"]!r}')
        if item['correctness_grader'] not in VALID_GRADERS:
            raise ValueError(
                f'{path}: case {item["id"]!r} has invalid correctness_grader '
                f'{item["correctness_grader"]!r}'
            )
        if item['id'] in seen_ids:
            raise ValueError(f'{path}: duplicate case id {item["id"]!r}')
        seen_ids.add(item['id'])

        case = {
            **item,
            'obscure': item.get('obscure', False),
            'acceptable': item.get('acceptable', []),
            'expected_sources': item.get('expected_sources', []),
            'must_reject_premise': item.get('must_reject_premise', False),
            'verify': item.get('verify', ''),
            'notes': item.get('notes', ''),
        }
        cases.append(case)

    return cases


def filter_cases(cases: list[dict[str, Any]], ids: list[str]) -> list[dict[str, Any]]:
    """
    Filter a case list to a subset of ids, preserving original order

    Raises:
        ValueError: if any requested id is not present in `cases`
    """
    wanted = set(ids)
    found = {c['id'] for c in cases}
    missing = wanted - found
    if missing:
        raise ValueError(f'Unknown case ids: {sorted(missing)}')
    return [c for c in cases if c['id'] in wanted]
