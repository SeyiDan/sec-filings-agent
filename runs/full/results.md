# Eval results

Run: 2026-12-02 15:25. 150 FinanceBench open-source questions. Graded by an LLM judge (Claude Sonnet 5.5) against the reference answers.

| System | Accuracy | Answered | Accuracy when answered | Said not found | Confidently wrong | Errors | Read the evidence page | Avg tool calls | Cost / question (USD) | Latency p50 (s) |
|---|---|---|---|---|---|---|---|---|---|---|
| agent-haiku | 85.3% | 96.0% | 88.9% | 4.0% | 10.7% | 0 | 76.0% | 6.0 | 0.0019 | 14.7 |
| agent-sonnet | 92.0% | 99.3% | 92.6% | 0.7% | 7.3% | 0 | 88.0% | 6.2 | 0.0351 | 12.4 |
| closed-book | 83.3% | 96.7% | 86.2% | 3.3% | 13.3% | 0 | - | 0.0 | 0.0074 | 7.1 |
| oracle-page | 94.0% | 100.0% | 94.0% | 0.0% | 6.0% | 0 | - | 0.0 | 0.0119 | 6.2 |

Accuracy by question type:

| System | domain-relevant | metrics-generated | novel-generated |
|---|---|---|---|
| agent-haiku | 82.0% | 96.0% | 78.0% |
| agent-sonnet | 90.0% | 98.0% | 88.0% |
| closed-book | 88.0% | 98.0% | 64.0% |
| oracle-page | 90.0% | 98.0% | 94.0% |

Judge check: on questions whose reference answer is a single number, the deterministic numeric check (within 1%, unit scale allowed) and the LLM judge agree on:

- agent-haiku: 98.1% of 52 numeric questions (numeric-check accuracy 92.3%)
- agent-sonnet: 100.0% of 52 numeric questions (numeric-check accuracy 96.2%)
- closed-book: 100.0% of 52 numeric questions (numeric-check accuracy 96.2%)
- oracle-page: 100.0% of 52 numeric questions (numeric-check accuracy 96.2%)

Cost is the API-equivalent cost the Claude Agent SDK reports (Anthropic list prices), excluding the judge.
