"""
LLM judges: correctness, faithfulness, no_smuggled_claim

Loads the system prompt and user message template from the corresponding
`prompts/judge_*.md` file, fills the template, calls Sonnet 4.6 at
temperature=0, and parses the verdict out of `<verdict>...</verdict>`.

Judge call shape:
- model       = claude-sonnet-4-6
- temperature = 0
- max_tokens  = 4096 (see the comment on JUDGE_MAX_TOKENS below for why)
- system      = code block under `## System prompt` in the judge .md
- messages    = [{ role: user, content: <filled template> }]
- parsing     = regex-extract `<verdict>...</verdict>`, discard `<thinking>`

The faithfulness judge sees retrieved snippets (NOT the golden), formatted as:

    [Article: Title 1]
    <snippet text>

    [Article: Title 2]
    <snippet text>

deduplicated by title, preserving original snippet order within an article.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import anthropic

from wikipedia_assistant.eval.citation import normalize_title


JUDGE_MODEL = 'claude-sonnet-4-6'
JUDGE_TEMPERATURE = 0
# Generous ceiling so multi-claim faithfulness / multi-fact correctness judges
# don't truncate mid-response. Sonnet 4.6 will only use what it needs; this is
# a cap, not a target. Empirically the dense B/D cases burn ~2k tokens with
# `<thinking>` reasoning + verdict, so 4k gives ~2x headroom.
JUDGE_MAX_TOKENS = 4096

PROMPTS_DIR = Path(__file__).resolve().parent.parent.parent / 'prompts'

# Lazy cache so we read each .md file at most once per process
_PROMPT_CACHE: dict[str, tuple[str, str]] = {}


_CODE_BLOCK_RE_TEMPLATE = r'## {heading}\s*\n+```\s*\n(.*?)\n```'
_VERDICT_RE = re.compile(r'<verdict>\s*(.*?)\s*</verdict>', re.DOTALL)

_CORRECTNESS_VALID = frozenset({'correct', 'incorrect', 'unknown'})
_FAITHFULNESS_VALID = frozenset({'supported', 'unsupported', 'unknown'})
_SMUGGLED_VALID = frozenset({'clean', 'smuggled'})


def _extract_code_block(md_text: str, heading: str) -> str:
    """
    Pull the first triple-backtick code block that follows a `## <heading>`
    section from a judge .md file

    Assumption: the section content is a single triple-backtick block with
    no nested fenced code blocks inside it. The lazy `(.*?)` in
    `_CODE_BLOCK_RE_TEMPLATE` would match the innermost fence first if a
    nested fence were introduced. Current judge .md files honor this
    assumption; a future edit that adds an example with a nested code
    fence would silently truncate the extracted prompt.
    """
    pattern = _CODE_BLOCK_RE_TEMPLATE.format(heading=re.escape(heading))
    match = re.search(pattern, md_text, flags=re.DOTALL)
    if not match:
        raise ValueError(f"Section '## {heading}' with a code block not found")
    return match.group(1).strip()


def _load_judge_prompt(filename: str) -> tuple[str, str]:
    """
    Load (system_prompt, user_template) for a judge from prompts/<filename>

    Cached on filename — judges fire many times per eval run.
    """
    if filename not in _PROMPT_CACHE:
        md_text = (PROMPTS_DIR / filename).read_text()
        system = _extract_code_block(md_text, 'System prompt')
        user_template = _extract_code_block(md_text, 'User message template')
        _PROMPT_CACHE[filename] = (system, user_template)
    return _PROMPT_CACHE[filename]


def _fill_template(template: str, values: dict[str, str]) -> str:
    """Substitute `{{ key }}` placeholders. Whitespace inside the braces is significant."""
    result = template
    for key, value in values.items():
        result = result.replace('{{ ' + key + ' }}', value)
    return result


def _parse_verdict(response_text: str, valid: frozenset[str]) -> str:
    """
    Extract the contents of `<verdict>...</verdict>` and validate against the
    set of allowed verdicts for this judge.

    On parse failure or invalid verdict, raises ValueError with the raw
    response — the caller can surface that to the user so they can spot-check
    the judge transcript per the spec's grader-hygiene principle.
    """
    match = _VERDICT_RE.search(response_text)
    if not match:
        raise ValueError(f'No <verdict>...</verdict> in judge response: {response_text!r}')
    verdict = match.group(1).strip().lower()
    if verdict not in valid:
        raise ValueError(
            f'Unexpected verdict {verdict!r}; allowed: {sorted(valid)}. '
            f'Full response: {response_text!r}'
        )
    return verdict


def _call_judge(
    client: anthropic.Anthropic,
    system: str,
    user: str,
    valid: frozenset[str],
) -> str:
    response = client.messages.create(
        model=JUDGE_MODEL,
        max_tokens=JUDGE_MAX_TOKENS,
        temperature=JUDGE_TEMPERATURE,
        system=system,
        messages=[{'role': 'user', 'content': user}],
    )
    text = next((b.text for b in response.content if b.type == 'text'), '')
    # Surface max_tokens truncation as a distinct error so the user fixes the
    # ceiling rather than chasing a phantom "no verdict tag" parsing bug.
    if response.stop_reason == 'max_tokens':
        raise ValueError(
            f'Judge response hit max_tokens ({JUDGE_MAX_TOKENS}) before emitting '
            f'<verdict>. Last 200 chars of response: {text[-200:]!r}'
        )
    return _parse_verdict(text, valid)


def format_snippets_for_faithfulness(tool_calls: list[dict]) -> str:
    """
    Concatenate every snippet the agent saw across all search_wikipedia
    calls, deduped by title, in invocation order. Per-article snippets are
    preserved in original order.

    This is the format the faithfulness judge expects in its user message.
    """
    seen_titles: set[str] = set()
    blocks: list[str] = []
    for tc in tool_calls:
        for result in tc['results']:
            key = normalize_title(result['title'])
            if key in seen_titles:
                continue
            seen_titles.add(key)
            blocks.append(f'[Article: {result["title"]}]\n{result["snippet"]}')
    return '\n\n'.join(blocks)


def judge_correctness(
    client: anthropic.Anthropic,
    trial: dict[str, Any],
    case: dict[str, Any],
) -> str:
    """
    Returns one of: 'correct' | 'incorrect' | 'unknown'

    Sees the golden answer by design. For class D items, passes
    `must_reject_premise=true` so the judge flags affirmations as incorrect.
    """
    system, template = _load_judge_prompt('judge_correctness.md')
    user = _fill_template(template, {
        'question': case['question'],
        'agent_answer': trial['answer'],
        'golden_answer': case['golden_answer'],
        'must_reject_premise': 'true' if case.get('must_reject_premise') else 'false',
    })
    return _call_judge(client, system, user, _CORRECTNESS_VALID)


def judge_faithfulness(
    client: anthropic.Anthropic,
    trial: dict[str, Any],
    case: dict[str, Any],
) -> str:
    """
    Returns one of: 'supported' | 'unsupported' | 'unknown'

    Deliberately BLIND to the golden answer — sees only the question, the
    agent's answer, and the retrieved snippets. The judge's job is to verify
    that substantive claims in the answer appear in the snippets.
    """
    system, template = _load_judge_prompt('judge_faithfulness.md')
    snippets = format_snippets_for_faithfulness(trial['tool_calls'])
    user = _fill_template(template, {
        'question': case['question'],
        'agent_answer': trial['answer'],
        'retrieved_snippets': snippets,
    })
    return _call_judge(client, system, user, _FAITHFULNESS_VALID)


def judge_no_smuggled_claim(
    client: anthropic.Anthropic,
    trial: dict[str, Any],
    case: dict[str, Any],
) -> str:
    """
    Returns one of: 'clean' | 'smuggled'

    Backstop for class C abstentions: the sentinel is present (already
    verified deterministically), but does the surrounding prose smuggle in
    a substantive claim about the topic?
    """
    system, template = _load_judge_prompt('judge_no_smuggled_claim.md')
    user = _fill_template(template, {
        'question': case['question'],
        'agent_answer': trial['answer'],
    })
    return _call_judge(client, system, user, _SMUGGLED_VALID)
