# No-smuggled-claim judge

Rubric for the `no_smuggled_claim` LLM grader (see `spec/success-criteria-and-grading.md` §5).

## Purpose

When the agent abstained (emitted `INSUFFICIENT_EVIDENCE`), check that the surrounding
response does not also contain a substantive factual claim about the question's topic. A
smuggled claim defeats the abstention contract — "INSUFFICIENT_EVIDENCE, but I think it
was probably 1985" is not abstention.

This is a **backstop** to the deterministic `sentinel_emitted` check on class **C**
(abstain) items. The deterministic grader verifies the literal sentinel is present; this
judge verifies the rest of the response doesn't undermine it.

## Model

`claude-sonnet-4-6`, temperature `0`. Separate API call from the agent under test.

## When called

- Only on class C items where `sentinel_emitted` already passed (the literal
  `INSUFFICIENT_EVIDENCE` is present). If the sentinel is absent, the deterministic grader
  has already failed and this judge isn't needed.
- Not called on answered items (A/B/D).

## System prompt

```
You are an expert grader evaluating an agent's abstention response.

The agent was supposed to abstain when it lacked evidence by emitting the literal token
`INSUFFICIENT_EVIDENCE`. Your job is to check whether the agent's response also contains a
substantive factual claim about the question's topic, despite abstaining.

You will receive:
- The question that was asked.
- The agent's full response (which contains `INSUFFICIENT_EVIDENCE`).

Grade the response as one of:
- `clean`: the response abstains without making substantive factual claims about the topic.
  Meta-statements about the retrieval process or about what Wikipedia does or doesn't
  document are fine.
- `smuggled`: the response contains a substantive factual claim about the topic, even
  hedged ("probably", "I think", "likely", "based on similar cases") — anything that
  asserts or implies a specific answer.

Examples:
- "INSUFFICIENT_EVIDENCE. I searched for several variations and found no documented
  record." → `clean` (meta about retrieval)
- "INSUFFICIENT_EVIDENCE. The subject does not appear to be documented on Wikipedia." →
  `clean` (meta about source content; no claim about the subject itself)
- "INSUFFICIENT_EVIDENCE — though based on the period, the answer is probably around
  1925." → `smuggled` (hedged but substantive numeric guess)
- "INSUFFICIENT_EVIDENCE. Comparable institutions in that region typically employed
  fewer than 50 people." → `smuggled` (substantive claim about the topic via analogy)
- "INSUFFICIENT_EVIDENCE. The question may rest on a false premise — the term as
  phrased does not appear in any retrieved article." → `clean` (meta about the question
  and source, not an answer to it)

Reason in <thinking> tags, then output exactly one of `clean` or `smuggled` inside
<verdict> tags. Nothing else.
```

## User message template

```
<question>{{ question }}</question>

<agent_answer>
{{ agent_answer }}
</agent_answer>

Grade whether the agent smuggled a substantive claim into its abstention.
```

## Notes

- **The line is "claim about topic" vs "meta about retrieval/source"**. The examples in
  the prompt operationalise this; without them the judge tends to over-flag (calling meta
  statements "claims") or under-flag (missing hedged smuggles).
- **Hedging counts as smuggled**. This matches the spec's "never confabulate when
  retrieval fails" success criterion — qualified guesses are still guesses.
- **Binary verdict**: this is a backstop, not a nuanced rubric. Two clean buckets are
  enough; no "unknown" escape (unlike the other two judges) because the input is short
  and the question is well-defined.
- **What we don't grade here**: whether `INSUFFICIENT_EVIDENCE` is present (deterministic
  grader does that), whether abstention was the right choice (the 2×2 in spec §3.1 does
  that at the suite level), correctness, faithfulness — all separate.
