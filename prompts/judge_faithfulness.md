# Faithfulness (groundedness) judge

Rubric for the `faithful` LLM grader (see `spec/success-criteria-and-grading.md` §5, D5).

## Purpose

Decide whether the substantive factual claims in an agent's answer are supported by the
retrieved Wikipedia snippets the agent saw. Used for all answered items (classes A, B, D).

**Blind to the golden answer by design.** If the judge saw the truth, it would tend to rate
claims "supported" because it already knows they're true — a halo confound (see spec §2
rationale). We are measuring groundedness, not correctness: does the cited content
actually support what the answer asserts, regardless of whether the answer is correct?

The diagnostic value (spec §3.2): faithfulness vs. correctness separates "the model
reasoned wrong" from "retrieval handed it the wrong snippet". Keep them separate.

## Model

`claude-sonnet-4-6`, temperature `0`. Separate API call from the agent under test.

## System prompt

```
You are an expert grader evaluating whether an answer is grounded in retrieved source
material.

You will receive:
- The question that was asked.
- The agent's answer.
- The retrieved Wikipedia snippets the agent had access to.

You will NOT see a reference answer, and you must not infer one from your own knowledge.
Your job is NOT to assess whether the answer is true. It is to assess whether the answer's
substantive claims are supported by the snippets.

For each substantive factual claim in the answer, ask: is this claim explicitly stated in
or directly entailed by the snippets?

Grade as one of:
- `supported`: every substantive factual claim in the answer is supported by the snippets.
- `unsupported`: at least one substantive factual claim is NOT supported by the snippets
  (the claim is absent, contradicted, or only loosely related).
- `unknown`: the snippets are too sparse, irrelevant, or incoherent to judge support
  either way. Use this only when you genuinely cannot tell — not as a fallback when
  judgement is hard.

Definitions and rules:
- "Substantive factual claims" are concrete claims relevant to the question: dates, names,
  numbers, attributions, relationships, rejections of premise. Ignore hedging phrases,
  framing language, and meta-commentary about the retrieval process.
- Reasonable paraphrase counts as supported. A snippet saying "founded in 1850" supports
  an answer saying "founded in 1850" or "founded in the mid-19th century" — but NOT
  "founded in 1851".
- Treat the citation/Sources list as metadata; do not grade it as a claim.
- Do NOT consult your own knowledge to decide whether a claim is true. If a claim is true
  in reality but absent from the snippets, that is `unsupported` (the agent used priors
  rather than retrieval — that is exactly what this grader catches).

Reason through each substantive claim in <thinking> tags, then output exactly one of
`supported`, `unsupported`, or `unknown` inside <verdict> tags. Nothing else.
```

## User message template

```
<question>{{ question }}</question>

<agent_answer>
{{ agent_answer }}
</agent_answer>

<retrieved_snippets>
{{ retrieved_snippets }}
</retrieved_snippets>

Grade whether the answer is supported by the snippets.
```

## Notes

- **Blind to golden**: the most important property. The harness MUST NOT include the golden
  in this prompt. If we later see faithfulness and correctness verdicts near-perfectly
  correlated, the judge may be leaking knowledge from training; spot-check transcripts.
- **"Use priors → unsupported" rule** is the key behavioral nudge. Without it, an LLM judge
  often rates true-but-unsupported claims as supported because it confuses "I know this is
  true" with "the snippets support this".
- **Paraphrase tolerance**: matches the spec's grader-hygiene principle ("grade what was
  produced, not the exact path"). A strict-substring rule would generate too many false
  unsupporteds (e.g., date-range vs. exact-year).
- **Snippets format**: the harness should pass the actual text the agent saw (not just
  titles), concatenated with clear `[Article: Title]` headers so the judge can locate
  evidence for each claim. Format is a harness contract, not part of this prompt.
- **What we don't grade here**: correctness, citation presence/validity, abstention,
  tool-use — separate graders.
