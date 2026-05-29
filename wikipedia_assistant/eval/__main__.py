"""
Eval harness CLI

Two subcommands matching the two-step pipeline:

    wikipedia-eval run   --cases evals/cases_dev.yaml  --output-dir runs/<name> ...
    wikipedia-eval grade --input-dir runs/<name>       --cases evals/cases_dev.yaml ...

`run` writes a transcripts.jsonl in the output dir. `grade` reads that file,
writes a graded.jsonl and a metrics.json next to it, and prints a summary.

The `--items` flag on both subcommands restricts work to a comma-separated
subset of case ids, which is the recommended workflow for fast iteration
(`run --items A01,C04` then `grade` re-runs in seconds).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from wikipedia_assistant.eval import grade as grade_mod
from wikipedia_assistant.eval import report as report_mod
from wikipedia_assistant.eval import run as run_mod
from wikipedia_assistant.eval.cases import filter_cases, load_cases


def _parse_items(arg: str | None) -> list[str]:
    if not arg:
        return []
    return [x.strip() for x in arg.split(',') if x.strip()]


def _cmd_run(args: argparse.Namespace) -> int:
    cases = load_cases(args.cases)
    item_ids = _parse_items(args.items)
    if item_ids:
        cases = filter_cases(cases, item_ids)

    output_path = args.output_dir / 'transcripts.jsonl'
    run_mod.run_trials(
        cases,
        output_path,
        n_trials=args.n_trials,
        max_workers=args.workers,
    )
    return 0


def _cmd_grade(args: argparse.Namespace) -> int:
    cases = load_cases(args.cases)
    item_ids = _parse_items(args.items)
    if item_ids:
        cases = filter_cases(cases, item_ids)

    transcripts_path = args.input_dir / 'transcripts.jsonl'
    graded_path = args.input_dir / 'graded.jsonl'
    metrics_path = args.input_dir / 'metrics.json'

    graded = grade_mod.grade_trials(
        transcripts_path,
        cases,
        graded_path,
        max_workers=args.workers,
    )
    metrics = report_mod.aggregate(graded, cases)
    report_mod.write_metrics(metrics, metrics_path)
    report_mod.print_summary(metrics)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='wikipedia-eval',
        description='Run and grade the Wikipedia-QA agent eval suite.',
    )
    sub = parser.add_subparsers(dest='command', required=True)

    p_run = sub.add_parser('run', help='Run trials, write transcripts.jsonl')
    p_run.add_argument('--cases', type=Path, required=True,
                       help='Path to the YAML case file (e.g. evals/cases_dev.yaml)')
    p_run.add_argument('--output-dir', type=Path, required=True,
                       help='Directory to write transcripts.jsonl into (created if missing)')
    p_run.add_argument('--n-trials', type=int, default=3,
                       help='Trials per case (default: 3, per spec §7)')
    p_run.add_argument('--workers', type=int, default=5,
                       help='ThreadPoolExecutor max_workers (default: 5)')
    p_run.add_argument('--items', type=str, default=None,
                       help='Comma-separated case ids to restrict the run (e.g. "A01,C04")')
    p_run.set_defaults(func=_cmd_run)

    p_grade = sub.add_parser('grade', help='Grade transcripts and print/write metrics')
    p_grade.add_argument('--cases', type=Path, required=True,
                         help='Path to the YAML case file matching the transcripts')
    p_grade.add_argument('--input-dir', type=Path, required=True,
                         help='Directory containing transcripts.jsonl from a prior run')
    p_grade.add_argument('--workers', type=int, default=5,
                         help='ThreadPoolExecutor max_workers for judge calls (default: 5)')
    p_grade.add_argument('--items', type=str, default=None,
                         help=(
                             'Comma-separated case ids to restrict grading. '
                             'IMPORTANT: must match the --items used in the '
                             'corresponding `run` invocation — transcripts.jsonl '
                             'is expected to contain only the listed items. '
                             'A mismatch (e.g. transcripts has C03 but --items '
                             'omits it) will raise KeyError on the case lookup.'
                         ))
    p_grade.set_defaults(func=_cmd_grade)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
