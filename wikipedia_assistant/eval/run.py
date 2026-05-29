"""
Trial runner — calls the agent N times per case, writes one JSON line per
trial to transcripts.jsonl

Concurrency: bounded ThreadPoolExecutor. Each worker thread runs the agent's
sync `ask()` (which itself makes sync httpx + Anthropic SDK calls); the GIL
is released during the I/O waits so a thread pool gives a real speedup
without touching agent.py.

Output schema (one JSON object per line):

    {
      "item_id":    "A01",
      "trial_idx":  0,
      "question":   "What is the capital of Australia?",
      "model":      "claude-sonnet-4-6",
      "tool_calls": [{"query": "...", "results": [{"title": "...", "snippet": "..."}, ...]}, ...],
      "answer":     "...",
      "stop_reason":"end_turn",
      "timestamp":  "2026-05-29T03:50:00Z"
    }

Records are written in completion order (not item order). The grade step
loads them all into memory anyway so ordering doesn't matter.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import anthropic

from wikipedia_assistant.agent import MODEL, ask


def _run_one_trial(
    case: dict[str, Any],
    trial_idx: int,
    client: anthropic.Anthropic,
) -> dict[str, Any]:
    """
    Execute one trial and return the dict that gets serialized to JSONL

    Errors during the agent call propagate out of this function and surface
    as a future.result() exception in the caller — we deliberately don't
    catch-and-stuff into the transcript, so a transient API failure shows up
    as a hard stop rather than a silently-incomplete suite.
    """
    result = ask(case['question'], client=client)
    return {
        'item_id': case['id'],
        'trial_idx': trial_idx,
        'question': case['question'],
        'model': MODEL,
        'tool_calls': [
            {'query': tc.query, 'results': tc.results}
            for tc in result.tool_calls
        ],
        'answer': result.answer,
        'stop_reason': result.stop_reason,
        'timestamp': datetime.now(timezone.utc).isoformat(),
    }


def run_trials(
    cases: list[dict[str, Any]],
    output_path: Path,
    *,
    n_trials: int = 3,
    max_workers: int = 5,
) -> None:
    """
    Run `n_trials` trials per case and append each as a JSON line to
    `output_path` as it completes

    A single Anthropic client is shared across all worker threads — the SDK
    is documented as thread-safe.
    """
    client = anthropic.Anthropic()
    work = [(case, i) for case in cases for i in range(n_trials)]
    total = len(work)

    output_path.parent.mkdir(parents=True, exist_ok=True)

    # The file write is serialized through a lock so concurrent workers
    # can't interleave bytes within a JSON line. Using line-buffered text
    # mode means each line is flushed as soon as it's written, which makes
    # the on-disk file usefully tail-readable while a long run is in flight.
    file_lock = threading.Lock()
    started = time.monotonic()
    completed = 0

    with output_path.open('w', buffering=1) as f, ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = {
            ex.submit(_run_one_trial, case, idx, client): (case['id'], idx)
            for case, idx in work
        }
        print(f'Running {total} trials ({len(cases)} cases × {n_trials}) with {max_workers} workers...')
        for future in as_completed(futures):
            case_id, trial_idx = futures[future]
            try:
                record = future.result()
            except Exception as exc:
                # Bail noisily — the harness shouldn't paper over agent failures.
                # Cancel pending futures so the user sees the error in seconds
                # rather than waiting for the threadpool to drain a ~90-trial
                # queue.
                print(f'\n[FAIL] {case_id} trial {trial_idx}: {type(exc).__name__}: {exc}', file=sys.stderr)
                ex.shutdown(cancel_futures=True)
                raise
            line = json.dumps(record, ensure_ascii=False)
            with file_lock:
                f.write(line + '\n')
            completed += 1
            elapsed = time.monotonic() - started
            print(
                f'  [{completed:>3}/{total}] {case_id} t{trial_idx}  '
                f'tool_calls={len(record["tool_calls"])}  '
                f'stop={record["stop_reason"]}  '
                f'({elapsed:.1f}s elapsed)'
            )

    print(f'Wrote {completed} transcripts to {output_path}')
