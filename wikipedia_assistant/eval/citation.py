"""
Citation block extraction and title normalization

The agent's response, on answered items, ends with a Sources block:

    Sources:
    - <Wikipedia article title 1>
    - <Wikipedia article title 2>

Extraction rule:

  1. Find the LAST line matching `^\\**Sources:\\**\\s*$` (case-sensitive
     "Sources"; surrounding `*` markdown allowed).
  2. From the next line, read each line matching `^-\\s+(.+?)\\s*$` as a
     cited title.
  3. Stop on a blank line or end of message.

The "last occurrence" rule means a stray "Sources:" mentioned earlier in the
prose doesn't confuse the extractor — the real block is always the last one.

Title-matching for citation_valid is case-insensitive and whitespace-trimmed.
"""

import re
from collections.abc import Iterable


_SOURCES_HEADING_RE = re.compile(r'^\**Sources:\**\s*$')
_BULLET_RE = re.compile(r'^-\s+(.+?)\s*$')


def extract_sources(answer: str) -> list[str]:
    """
    Extract cited Wikipedia article titles from an agent response

    Args:
        answer (str): the full agent response text

    Returns:
        Ordered list of cited titles. Empty list when no Sources block exists
        (or it exists but has no bullets before a blank line / EOM).
    """
    lines = answer.splitlines()

    # Find the last line that is exactly a `Sources:` heading
    heading_idx = -1
    for i, line in enumerate(lines):
        if _SOURCES_HEADING_RE.match(line):
            heading_idx = i

    if heading_idx == -1:
        return []

    sources: list[str] = []
    for line in lines[heading_idx + 1:]:
        if not line.strip():
            break
        match = _BULLET_RE.match(line)
        if not match:
            break
        sources.append(match.group(1))
    return sources


def normalize_title(title: str) -> str:
    """Case-fold + strip whitespace, for citation-validity comparisons"""
    return title.strip().casefold()


def returned_title_set(tool_calls: Iterable[dict]) -> set[str]:
    """
    Build the set of normalized titles returned by `search_wikipedia` across
    all tool calls in a trial. Used by the citation_valid grader.

    Args:
        tool_calls (Iterable[dict]): the trial's tool_calls field
            (each element has a `results` list of `{title, snippet}` dicts)

    Returns:
        Set of normalized titles. Empty when no tool calls were made.
    """
    return {
        normalize_title(r['title'])
        for tc in tool_calls
        for r in tc['results']
    }
