# Eval results

Run: 2026-12-02 18:39. 150 FinanceBench open-source questions. Graded by an LLM judge (Claude Sonnet 5.5) against the reference answers.

| System | Accuracy | Answered | Accuracy when answered | Said not found | Confidently wrong | Errors | Read the evidence page | Avg tool calls | Cost / question (USD) | Latency p50 (s) |
|---|---|---|---|---|---|---|---|---|---|---|
| agent-haiku | 86.0% | 96.7% | 89.0% | 3.3% | 10.7% | 0 | 76.7% | 6.0 | 0.0019 | 14.8 |
| agent-sonnet | 92.7% | 100.0% | 92.7% | 0.0% | 7.3% | 0 | 88.7% | 6.3 | 0.0351 | 12.6 |
| closed-book | 84.7% | 98.0% | 86.4% | 2.0% | 13.3% | 0 | - | 0.0 | 0.0075 | 7.2 |
| oracle-page | 94.0% | 100.0% | 94.0% | 0.0% | 6.0% | 0 | - | 0.0 | 0.0119 | 6.3 |

Accuracy by question type:

| System | domain-relevant | metrics-generated | novel-generated |
|---|---|---|---|
| agent-haiku | 82.0% | 96.0% | 80.0% |
| agent-sonnet | 90.0% | 98.0% | 90.0% |
| closed-book | 88.0% | 98.0% | 68.0% |
| oracle-page | 90.0% | 98.0% | 94.0% |

Judge check: on questions whose reference answer is a single number, the deterministic numeric check (within 1%, unit scale allowed) and the LLM judge agree on:

- agent-haiku: 98.1% of 52 numeric questions (numeric-check accuracy 92.3%)
- agent-sonnet: 100.0% of 52 numeric questions (numeric-check accuracy 96.2%)
- closed-book: 100.0% of 52 numeric questions (numeric-check accuracy 96.2%)
- oracle-page: 100.0% of 52 numeric questions (numeric-check accuracy 96.2%)

Cost is the API-equivalent cost the Claude Agent SDK reports (Anthropic list prices), excluding the judge.
