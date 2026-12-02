# Eval results

Run: 2026-12-02 13:57. 12 FinanceBench open-source questions (stratified sample, seed 3). Graded by an LLM judge (Claude Sonnet 5.5) against the reference answers.

| System | Accuracy | Answered | Accuracy when answered | Said not found | Confidently wrong | Errors | Read the evidence page | Avg tool calls | Cost / question (USD) | Latency p50 (s) |
|---|---|---|---|---|---|---|---|---|---|---|
| agent-haiku | 100.0% | 100.0% | 100.0% | 0.0% | 0.0% | 0 | 83.3% | 5.3 | 0.0016 | 21.9 |
| agent-sonnet | 100.0% | 100.0% | 100.0% | 0.0% | 0.0% | 0 | 91.7% | 6.1 | 0.0352 | 11.6 |
| closed-book | 100.0% | 100.0% | 100.0% | 0.0% | 0.0% | 0 | - | 0.0 | 0.0081 | 8.3 |
| oracle-page | 100.0% | 100.0% | 100.0% | 0.0% | 0.0% | 0 | - | 0.0 | 0.0106 | 7.4 |

Accuracy by question type:

| System | domain-relevant | metrics-generated | novel-generated |
|---|---|---|---|
| agent-haiku | 100.0% | 100.0% | 100.0% |
| agent-sonnet | 100.0% | 100.0% | 100.0% |
| closed-book | 100.0% | 100.0% | 100.0% |
| oracle-page | 100.0% | 100.0% | 100.0% |

Judge check: on questions whose reference answer is a single number, the deterministic numeric check (within 1%, unit scale allowed) and the LLM judge agree on:

- agent-haiku: 100.0% of 4 numeric questions (numeric-check accuracy 100.0%)
- agent-sonnet: 100.0% of 4 numeric questions (numeric-check accuracy 100.0%)
- closed-book: 100.0% of 4 numeric questions (numeric-check accuracy 100.0%)
- oracle-page: 100.0% of 4 numeric questions (numeric-check accuracy 100.0%)

Cost is the API-equivalent cost the Claude Agent SDK reports (Anthropic list prices), excluding the judge.
