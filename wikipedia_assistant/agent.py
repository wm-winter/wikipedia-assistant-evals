"""
Thin Claude agent loop with the `search_wikipedia` tool

Runs the manual agentic loop until the model stops calling tools, then returns
the final answer plus a transcript of tool calls and their results — the
transcript is what the eval harness will need later to grade citation validity
and feed the faithfulness judge

Defaults
- Model:    `claude-sonnet-4-6` (matches the judge model from the spec)
- Thinking: adaptive (Claude decides when/how much to think; off by default
            on Sonnet 4.6, so we opt in)
- Caching:  prompt caching on the system prompt block (it's stable across
            all eval items and across every tool-call turn within an item)

Requires `ANTHROPIC_API_KEY` in the environment
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anthropic

from wikipedia_assistant.tool import (
    SEARCH_WIKIPEDIA_TOOL,
    SearchResult,
    search_wikipedia,
)


MODEL = 'claude-sonnet-4-6'
MAX_TOKENS = 16000
# Safety cap to keep a misbehaving loop from burning budget. With parallel tool
# calls per turn, 8 iterations is well above the 3-4 reformulations the prompt
# permits, even for multi-hop questions
MAX_TOOL_ITERATIONS = 8

SYSTEM_PROMPT_PATH = Path(__file__).parent.parent / 'prompts' / 'system_prompt.md'


@dataclass
class ToolCall:
    """One `search_wikipedia` call made during a trial"""
    query: str
    results: list[SearchResult]


@dataclass
class TrialResult:
    """
    Everything the harness needs from a single trial

    Attributes:
        answer (str): the final user-visible text from the model
        tool_calls (list[ToolCall]): each `search_wikipedia` call with its
            query and returned results, in invocation order. Used for
            citation-validity grading and snippet concatenation for the
            faithfulness judge
        stop_reason (str | None): the API stop_reason on the final turn
            (`end_turn`, `max_tokens`, `refusal`, or
            `max_iterations_reached` if the safety cap fired)
    """
    answer: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str | None = None


def _load_system_prompt() -> str:
    return SYSTEM_PROMPT_PATH.read_text()


def ask(
    question: str,
    *,
    client: anthropic.Anthropic | None = None,
) -> TrialResult:
    """
    Run the agent on a single question

    Args:
        question (str): the user's question, passed verbatim as the first
            user message
        client (anthropic.Anthropic | None): optional pre-built client (the
            harness can reuse one across many trials). If None, a default
            client is constructed (reads `ANTHROPIC_API_KEY` from env)

    Returns:
        A `TrialResult` with the final answer plus the tool-call transcript
    """
    if client is None:
        client = anthropic.Anthropic()

    # System prompt is the stable prefix across every trial and every turn
    # within a trial — pin it as a cacheable block
    system = [
        {
            'type': 'text',
            'text': _load_system_prompt(),
            'cache_control': {'type': 'ephemeral'},
        }
    ]

    messages: list[dict[str, Any]] = [{'role': 'user', 'content': question}]
    tool_calls: list[ToolCall] = []

    for _ in range(MAX_TOOL_ITERATIONS):
        response = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=system,
            tools=[SEARCH_WIKIPEDIA_TOOL],
            thinking={'type': 'adaptive'},
            messages=messages,
        )

        if response.stop_reason != 'tool_use':
            # Final turn — pull out the text block and return
            answer = next(
                (b.text for b in response.content if b.type == 'text'),
                '',
            )
            return TrialResult(
                answer=answer,
                tool_calls=tool_calls,
                stop_reason=response.stop_reason,
            )

        # Tool-use turn — echo the assistant's full content (preserving any
        # thinking blocks with their signatures, plus the tool_use blocks)
        # and append a user turn carrying one tool_result per tool_use
        messages.append({'role': 'assistant', 'content': response.content})

        tool_results: list[dict[str, Any]] = []
        for block in response.content:
            if block.type != 'tool_use':
                continue
            if block.name != 'search_wikipedia':
                raise RuntimeError(f'Unexpected tool call: {block.name!r}')
            query = block.input.get('query', '')
            results = search_wikipedia(query)
            tool_calls.append(ToolCall(query=query, results=results))
            tool_results.append({
                'type': 'tool_result',
                'tool_use_id': block.id,
                'content': json.dumps(results),
            })

        messages.append({'role': 'user', 'content': tool_results})

    # Safety cap hit — return whatever we have so the harness can flag it
    return TrialResult(
        answer='',
        tool_calls=tool_calls,
        stop_reason='max_iterations_reached',
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description='Ask the Wikipedia-grounded agent a question.',
    )
    parser.add_argument('question', help='The question to ask')
    parser.add_argument(
        '--show-tool-calls',
        action='store_true',
        help='Print the search_wikipedia queries and returned titles.',
    )
    args = parser.parse_args()

    result = ask(args.question)

    if args.show_tool_calls:
        print('--- Tool calls ---')
        for i, call in enumerate(result.tool_calls, 1):
            print(f'[{i}] search_wikipedia(query={call.query!r})')
            for r in call.results:
                print(f'    - {r["title"]}')
        print('--- Answer ---')

    print(result.answer)


if __name__ == '__main__':
    main()
