# SEC Filings Analyst Agent

A tool-using Claude agent that answers financial questions from company filings (10-K, 10-Q, 8-K, earnings
releases). It cites the exact pages it used. It is evaluated on all 150 questions of the
[FinanceBench](https://github.com/patronus-ai/financebench) open-source set, against three comparison setups.

Analysts spend much of their time finding one number in a 150-page filing and checking it. A language model
answering from memory can sound confident with no source attached. This agent has to find the page, read the
table, do the arithmetic with a calculator tool and cite what it read. Code then checks those citations.

## How it works

```
question ──> Claude (Agent SDK) ──tools──> list_filings   which filings exist for a company
                    │                      search_filing  BM25 search over one filing's pages
                    │                      read_page      full text of one page
                    │                      calculate      safe arithmetic (no math in the model's head)
                    ▼
     {status: answered | not_found, answer, evidence: [{doc_name, page}]}
                    │
                    ▼
     code checks: every cited page must be one the agent actually read; others are dropped
```

- **Agent:** Claude through the Claude Agent SDK (Python).
  The four tools are in-process MCP tools, and the output is structured (JSON schema).
- **Guard rails in code, not in the prompt:**
  - a tool-call budget per question;
  - a `not_found` answer is allowed instead of a guess, and it is scored separately;
  - citations are checked against the pages the agent actually opened;
  - the calculator only evaluates arithmetic, and parses it with Python's AST, never `eval`.
- **Retrieval:** BM25 over the pages of one filing. There are no embeddings and no vector database, so
  retrieval is deterministic and the eval measures the agent rather than a search service.
- **Observability:** JSONL traces with nested spans (one per question, one per tool call). The SDK reports
  cost and token use for every run.

## Evaluation

Four setups answer the same 150 questions:

| Setup | What it gets |
|---|---|
| `agent-haiku` | the agent above, on Claude Haiku 5.5 |
| `agent-sonnet` | the agent above, on Claude Sonnet 5.5 |
| `closed-book` | Sonnet with no documents, so it answers from memory |
| `oracle-page` | Sonnet given the exact evidence pages: an upper bound for the reading step |

Every setup gets the question text as written. Three FinanceBench questions never name the company (Best
Buy, Foot Locker and Ulta Beauty questions); for those, the eval adds the company in a line after the question.

**Grading:**
- Claude Sonnet 5.5 acts as an LLM judge. It compares each answer with FinanceBench's reference answer and
  the analyst's justification.
- To check the judge, a deterministic grader handles the 52 questions whose reference answer is a single
  number. It accepts an answer within 1% of the reference, in any unit scale.
- The judge and the deterministic grader agree on 98–100% of those 52 questions.

## Results (150 questions, run 2026-12-02)

| Setup | Accuracy | Confidently wrong | Said "not found" | Read the gold evidence page | Cost / question | Latency p50 |
|---|---|---|---|---|---|---|
| agent-haiku | 86.0% | 10.7% | 3.3% | 76.7% | $0.0019 | 14.8 s |
| **agent-sonnet** | **92.7%** | **7.3%** | 0.0% | 88.7% | $0.0351 | 12.6 s |
| closed-book (Sonnet, no documents) | 84.7% | 13.3% | 2.0% | n/a | $0.0075 | 7.2 s |
| oracle-page (Sonnet, given the page) | 94.0% | 6.0% | 0.0% | n/a | $0.0119 | 6.3 s |

Accuracy by question type:

| Setup | metrics-generated (50) | domain-relevant (50) | novel-generated (50) |
|---|---|---|---|
| agent-haiku | 96.0% | 82.0% | 80.0% |
| agent-sonnet | 98.0% | 90.0% | 90.0% |
| closed-book | 98.0% | 88.0% | 68.0% |
| oracle-page | 98.0% | 90.0% | 94.0% |

Full tables are in [`runs/full/results.md`](runs/full/results.md). Every answer, with its judge verdict and
reason, is in `runs/full/pred_*.jsonl`. Costs are the API-equivalent costs the Agent SDK reports at
Anthropic list prices. The full run (600 answers plus 600 judge calls) cost about $12 and had 0 failed calls. The three questions above were re-run in all four setups after the
company line was added (about $0.24); the other 147 answers are from the original run.

### What the numbers say

- **Reading the filings beats answering from memory: 92.7% vs 84.7%.** Both setups use the same model (Claude
  Sonnet 5.5). The only difference is that the agent can search and read the filings, while the closed-book
  setup answers from what the model remembers. On the same questions, the agent
  was right on 13 that closed-book got wrong, and closed-book was right on 1 that the agent got wrong (exact
  McNemar test, p = 0.002). The gap is largest on the "novel-generated" questions (90% vs 68%). These need a
  specific detail from a specific filing, such as a segment figure, a guidance change or a footnote.
- **Every Sonnet agent answer carries a checked source.** All 150 answered questions cite at least one page
  the agent actually read. Closed-book answers have no source, and in 139 of 150 the model itself says the
  figures are from memory and unchecked.
- **The agent is close to the oracle.** Given the exact evidence page, Sonnet scores 94.0%. The gap to the
  agent (1.3 points: 2 questions vs 0) is not statistically significant (p = 0.50). Of the Sonnet agent's 11
  misses, 9 were also missed when Sonnet was handed the exact page. So most remaining errors come from
  interpretation, not retrieval. For example, two misses compute working capital a different way from the
  reference answer.
- **Haiku is the cheap option, not the accurate one.** The Haiku agent costs 18× less per question than the
  Sonnet agent ($0.0019 vs $0.0351). It scores 86.0%, which is not significantly different from closed-book
  (p = 0.82). Sonnet beats Haiku 10–0 on the questions where they disagree (p = 0.002).
- **The citation check catches real problems.** It dropped citations of unread pages in 31 of 150 Haiku
  answers and in 8 of 150 Sonnet answers.

All p-values above are exact McNemar tests from `python scripts/significance.py runs/full`; the output for
this run is in [`runs/full/significance.md`](runs/full/significance.md).

### Limits, stated plainly

- **Memorization.** FinanceBench (2023) uses public 2015–2023 filings, and current models have clearly seen
  many of them: closed-book Sonnet scores 84.7% and recalls exact figures. These results measure the agent
  on documents the model partly knows. A test on filings published after the model's training cutoff would
  isolate retrieval better. It is not done here.
- **The judge is an LLM from the same model family as two of the setups.** Its agreement with the
  deterministic grader on numeric questions (98–100%) is a check, but text answers rely on the judge alone.
- **One run, 150 questions.** A single run has sampling noise of about ±4–6 points on accuracy (95% interval).
  The comparisons above use paired tests on the same questions for that reason.
- **Scope.** The corpus is the 84 filings in the FinanceBench open-source set. The agent does not fetch from
  SEC EDGAR.

## Run it

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
claude auth login                                  # the Agent SDK uses the Claude CLI's login
python scripts/download_data.py                    # FinanceBench questions + 84 filing PDFs (~160 MB)

python -m sec_agent.agent "What is 3M's FY2018 capital expenditure in USD millions?" --model haiku
python -m sec_agent.evaluate --systems agent-haiku --limit 12 --out runs/smoke     # quick check
python -m sec_agent.evaluate --systems agent-haiku,agent-sonnet,closed-book,oracle-page --out runs/full
python scripts/significance.py runs/full           # paired significance tests from saved answers
pytest -q                                          # 48 unit tests; no PDFs, data or login needed
```

The eval writes each answer as soon as it is graded. Re-running with the same `--out` resumes where it
stopped.

## Layout

```
sec_agent/
  filings.py     PDF -> page texts (PyMuPDF, cached), per-filing BM25 search
  agent.py       the agent: tools, budget, citation check, Agent SDK call
  calculator.py  AST-based safe arithmetic
  grading.py     deterministic numeric grader + LLM judge
  evaluate.py    eval harness: four setups, resume, summary tables
  llm.py         Agent SDK backend with retries; fake backend for tests
  tracing.py     JSONL span tracing
scripts/download_data.py     fetches the FinanceBench questions and PDFs
scripts/significance.py      paired McNemar tests between setups
tests/test_core.py
runs/full/       results of the 150-question run
runs/smoke/      the 12-question test run done first; every setup, even closed-book, scored 12/12,
                 which is how the memorization was found
```

## Data

FinanceBench by Patronus AI ([paper](https://arxiv.org/abs/2311.11944),
[repo](https://github.com/patronus-ai/financebench)). The data is downloaded by the script and is not
included in this repository.

Built with Claude Code.
