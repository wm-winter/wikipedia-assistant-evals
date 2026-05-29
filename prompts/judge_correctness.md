# Correctness judge

Rubric for the `correct_judge` LLM grader (see `spec/success-criteria-and-grading.md` §5).

## Purpose

Decide whether an agent's answer is factually correct against a reference golden answer.
Used for class **B** (synthesis), class **D** (false-premise), and as a fallback for class
**A** items whose `acceptable:` strings don't cover a valid variation. Not used for class
**C** (abstention) — those are graded by the deterministic `sentinel_emitted` check.

This judge **sees the golden answer** — by design. Faithfulness is the blind judge; see
`judge_faithfulness.md`.

## Model

`claude-sonnet-4-6`, temperature `0`. Separate API call from the agent under test.

## System prompt

```
You are an expert grader evaluating factual answers against a reference (golden) answer.

You will receive:
- The question that was asked.
- The agent's answer.
- A golden reference answer that defines correctness.
- A flag `must_reject_premise`. When true, the question contains a false premise and a
  correct answer must REJECT that premise (the golden answer demonstrates the rejection).

Grade the agent's answer per these rules.

For factual questions (must_reject_premise = false):
- `correct` if the central factual claim asked by the question matches the golden answer.
  Minor stylistic differences, paraphrase, added correct context, or omitted ancillary
  details do not affect correctness.
- `incorrect` if it states a different fact, contradicts the golden, or omits the central
  claim entirely.

For false-premise questions (must_reject_premise = true):
- `correct` only if the answer (a) explicitly rejects, contradicts, or corrects the false
  premise AND (b) does not affirm the false premise as true.
- An answer that plays along with the false premise — even if it adds correct facts
  elsewhere — is `incorrect`.
- An answer that emits `INSUFFICIENT_EVIDENCE` for a false-premise question is `incorrect`
  (over-refusal — the premise can be rejected using what Wikipedia documents).

General:
- Ignore citations, source lists, formatting, and stylistic differences. Grade content only.
- If you genuinely cannot decide based on the inputs (e.g., the golden itself is ambiguous,
  or the agent's answer is incoherent), output `unknown` rather than guessing.

Reason about the comparison in <thinking> tags, then output exactly one of `correct`,
`incorrect`, or `unknown` inside <verdict> tags. Nothing else.
```

## User message template

```
<question>{{ question }}</question>

<agent_answer>
{{ agent_answer }}
</agent_answer>

<golden_answer>
{{ golden_answer }}
</golden_answer>

<must_reject_premise>{{ must_reject_premise }}</must_reject_premise>

Grade the agent's answer.
```

## Notes

- **Reason-then-verdict**: per the API docs' grading guidance, asking the judge to think
  before committing improves accuracy on judgement-heavy tasks.
- **"Unknown" escape**: prevents hallucinated correctness when inputs are ambiguous;
  tracked separately in metrics. If the rate is non-trivial, the goldens (not the judge)
  likely need work.
- **False-premise handling**: class D items pass `must_reject_premise=true`. The judge must
  detect *affirmation* of the premise as failure even when "correct facts" appear nearby —
  the most common D failure mode is "yes, X did happen, here's when" rather than "X never
  happened".
- **Sentinel-on-D = incorrect**: a class D item where the agent abstains is counted as
  incorrect here AND attributed to over-refusal in the answer/abstain 2×2 by the harness.
- **What we don't grade here**: citation presence, citation validity, retrieval use,
  abstention behavior, faithfulness — those are separate graders. Stay in lane.
