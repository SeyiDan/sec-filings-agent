"""Eval harness: FinanceBench open-source set (150 questions over 84 filings).

    python -m sec_agent.evaluate --systems agent-haiku --limit 10 --out runs/smoke
    python -m sec_agent.evaluate --systems agent-haiku,agent-sonnet,closed-book,oracle-page --out runs/full

Systems:
  agent-<model>   the agent with tools (list, search, read page, calculate)
  closed-book     Sonnet answers from memory, no documents (shows what retrieval adds)
  oracle-page     Sonnet is handed the exact evidence pages (an upper bound for the reading step)

Every answer is graded by the LLM judge; questions with a single-number reference are also
graded by the deterministic numeric check, and the agreement between the two is reported.
Predictions are written as they arrive; re-running with the same --out resumes.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import time
from pathlib import Path
from typing import Any

from .agent import answer_question
from .filings import FilingStore
from .grading import Judge, numeric_match, single_reference_number
from .llm import AgentSDKBackend, LLMBackend
from .tracing import Tracer

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = ROOT / "data" / "financebench" / "financebench_open_source.jsonl"

BASELINE_SCHEMA = {
    "type": "object",
    "properties": {"status": {"type": "string", "enum": ["answered", "not_found"]}, "answer": {"type": "string"}},
    "required": ["status", "answer"],
    "additionalProperties": False,
}
CLOSED_BOOK_PROMPT = ("You are a financial analyst. Answer the question from your own knowledge, concisely, in the "
                      "units asked. If you do not know, set status to not_found.")
ORACLE_PROMPT = ("You are a financial analyst. Answer the question using only the filing pages provided. Do the "
                 "arithmetic carefully, answer concisely in the units asked. If the pages do not contain the answer, "
                 "set status to not_found.")


# Short forms some questions use instead of the company's name.
COMPANY_SHORT_FORMS = {"American Express": "amex", "Johnson & Johnson": "jnj", "JPMorgan": "jpm"}


def names_company(question: str, company: str) -> bool:
    """True if the question mentions the company (its first word, or a known short form)."""
    q = question.lower()
    first = re.split(r"[^a-z0-9]+", company.lower())[0]
    short = COMPANY_SHORT_FORMS.get(company)
    return first in q or (short is not None and short in q)


def question_text(q: dict[str, Any]) -> str:
    """The question as the systems see it. A few FinanceBench questions never name the company
    (3 of the 150); for those, the company is added, as an analyst asking would know it."""
    if names_company(q["question"], q["company"]):
        return q["question"]
    return f"{q['question']}\n(Company: {q['company']})"


def load_questions(path: Path = QUESTIONS) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def pick(questions: list[dict[str, Any]], limit: int | None, seed: int) -> list[dict[str, Any]]:
    """A stratified sample across the three question types when --limit is set."""
    if not limit or limit >= len(questions):
        return questions
    rng = random.Random(seed)
    by_type: dict[str, list] = {}
    for q in questions:
        by_type.setdefault(q["question_type"], []).append(q)
    out = []
    types = sorted(by_type)
    for i, t in enumerate(types):
        n = limit // len(types) + (1 if i < limit % len(types) else 0)
        out += rng.sample(by_type[t], min(n, len(by_type[t])))
    return sorted(out, key=lambda q: q["financebench_id"])


async def run_baseline(kind: str, q: dict[str, Any], backend: LLMBackend, store: FilingStore) -> dict[str, Any]:
    start = time.perf_counter()
    if kind == "closed-book":
        system, prompt = CLOSED_BOOK_PROMPT, question_text(q)
    else:
        pages = []
        for ev in q["evidence"]:
            filing = store.get(ev["doc_name"])
            pages.append(f"[{ev['doc_name']}, page {ev['evidence_page_num']}]\n{filing.pages[ev['evidence_page_num']]}")
        system, prompt = ORACLE_PROMPT, "FILING PAGES:\n" + "\n\n".join(pages) + f"\n\nQUESTION:\n{question_text(q)}"
    res = await backend.complete(model="sonnet", system=system, prompt=prompt, schema=BASELINE_SCHEMA, effort="medium")
    data = res.data or {}
    return {"status": data.get("status", "error") if res.ok else "error", "answer": data.get("answer", ""),
            "evidence": [], "error": res.error, "cost_usd": res.cost_usd,
            "latency_ms": (time.perf_counter() - start) * 1000, "n_tool_calls": 0, "pages_read": [],
            "input_tokens": res.input_tokens, "output_tokens": res.output_tokens}


async def run_system(system: str, questions: list[dict[str, Any]], out_dir: Path, backend: LLMBackend,
                     judge: Judge, store: FilingStore, tracer: Tracer, concurrency: int) -> dict[str, dict]:
    path = out_dir / f"pred_{system}.jsonl"
    done: dict[str, dict] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            if rec.get("error") is None and rec.get("judge_correct") is not None:
                done[rec["id"]] = rec
    todo = [q for q in questions if q["financebench_id"] not in done]
    print(f"[{system}] {len(done)} cached, {len(todo)} to run", flush=True)
    sem = asyncio.Semaphore(concurrency)
    auth_failures = 0
    counter = {"n": 0}

    async def one(q: dict[str, Any]) -> None:
        nonlocal auth_failures
        async with sem:
            if auth_failures >= 3:
                return
            if system.startswith("agent-"):
                rec = await answer_question(question_text(q), model=system.split("-", 1)[1], store=store,
                                            tracer=tracer, cli_path=getattr(backend, "cli_path", None))
            else:
                rec = await run_baseline(system, q, backend, store)
            if rec.get("error") and ("authenticat" in rec["error"].lower() or "login" in rec["error"].lower()):
                auth_failures += 1
            answer = rec.get("answer", "") if rec.get("status") == "answered" else ""
            grade = await judge.grade(q["question"], q["answer"], q.get("justification") or "", answer)
        ref_num = single_reference_number(q["answer"])
        evidence_pages = {(e["doc_name"], e["evidence_page_num"]) for e in q["evidence"]}
        read = {tuple(p) for p in rec.get("pages_read", [])}
        rec.update(
            id=q["financebench_id"], question_type=q["question_type"], reference=q["answer"],
            judge_correct=grade.correct, judge_reason=grade.reason, judge_cost_usd=grade.cost_usd,
            judge_error=grade.error,
            numeric_reference=ref_num,
            numeric_correct=(numeric_match(ref_num, answer) if ref_num is not None else None),
            read_evidence_page=bool(evidence_pages & read) if system.startswith("agent-") else None,
            read_evidence_doc=bool({d for d, _ in evidence_pages} & {d for d, _ in read})
            if system.startswith("agent-") else None,
        )
        done[q["financebench_id"]] = rec
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, default=str) + "\n")
        counter["n"] += 1
        if counter["n"] % 10 == 0:
            print(f"[{system}] {counter['n']}/{len(todo)}", flush=True)

    await asyncio.gather(*(one(q) for q in todo))
    if auth_failures >= 3:
        raise SystemExit("Stopped: Claude login failed. Run `claude auth login` and re-run; finished answers are kept.")
    return done


def summarize(questions: list[dict[str, Any]], preds: dict[str, dict]) -> dict[str, Any]:
    recs = [preds[q["financebench_id"]] for q in questions if q["financebench_id"] in preds]
    n = len(recs)
    correct = sum(1 for r in recs if r["judge_correct"])
    answered = [r for r in recs if r["status"] == "answered"]
    not_found = sum(1 for r in recs if r["status"] == "not_found")
    errors = sum(1 for r in recs if r["status"] == "error" or r.get("error"))
    judge_errors = sum(1 for r in recs if r.get("judge_correct") is None)  # counted as wrong in accuracy
    wrong_answered = sum(1 for r in answered if r["judge_correct"] is False)
    by_type = {}
    for t in sorted({r["question_type"] for r in recs}):
        sub = [r for r in recs if r["question_type"] == t]
        by_type[t] = sum(1 for r in sub if r["judge_correct"]) / len(sub)
    num = [r for r in recs if r["numeric_correct"] is not None and r["judge_correct"] is not None]
    agree = sum(1 for r in num if r["numeric_correct"] == r["judge_correct"])
    lat = sorted(r["latency_ms"] for r in recs)
    agent = [r for r in recs if r.get("read_evidence_page") is not None]
    cost = sum(r.get("cost_usd") or 0 for r in recs)
    return {
        "n": n,
        "accuracy": correct / n if n else 0.0,
        "answered_rate": len(answered) / n if n else 0.0,
        "accuracy_when_answered": (sum(1 for r in answered if r["judge_correct"]) / len(answered)) if answered else 0.0,
        "not_found_rate": not_found / n if n else 0.0,
        "confidently_wrong_rate": wrong_answered / n if n else 0.0,
        "errors": errors,
        "judge_errors": judge_errors,
        "accuracy_by_type": by_type,
        "numeric_questions": len(num),
        "numeric_accuracy": (sum(1 for r in num if r["numeric_correct"]) / len(num)) if num else None,
        "judge_numeric_agreement": (agree / len(num)) if num else None,
        "read_evidence_page_rate": (sum(1 for r in agent if r["read_evidence_page"]) / len(agent)) if agent else None,
        "read_evidence_doc_rate": (sum(1 for r in agent if r["read_evidence_doc"]) / len(agent)) if agent else None,
        "avg_tool_calls": (sum(r.get("n_tool_calls", 0) for r in recs) / n) if n else 0.0,
        "cost_usd_per_question": cost / n if n else 0.0,
        "latency_s_p50": lat[len(lat) // 2] / 1000 if lat else 0.0,
        "judge_cost_usd": sum(r.get("judge_cost_usd") or 0 for r in recs),
    }


def render(res: dict[str, Any]) -> str:
    lines = ["# Eval results", "",
             f"Run: {res['run_at']}. {res['n_questions']} FinanceBench open-source questions"
             f"{' (stratified sample, seed ' + str(res['seed']) + ')' if res['sampled'] else ''}. "
             "Graded by an LLM judge (Claude Sonnet 5.5) against the reference answers.", "",
             "| System | Accuracy | Answered | Accuracy when answered | Said not found | Confidently wrong | Errors | "
             "Read the evidence page | Avg tool calls | Cost / question (USD) | Latency p50 (s) |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, m in res["systems"].items():
        ev = f"{m['read_evidence_page_rate']:.1%}" if m["read_evidence_page_rate"] is not None else "-"
        lines.append(f"| {name} | {m['accuracy']:.1%} | {m['answered_rate']:.1%} | {m['accuracy_when_answered']:.1%} | "
                     f"{m['not_found_rate']:.1%} | {m['confidently_wrong_rate']:.1%} | {m['errors']} | {ev} | "
                     f"{m['avg_tool_calls']:.1f} | {m['cost_usd_per_question']:.4f} | {m['latency_s_p50']:.1f} |")
    lines += ["", "Accuracy by question type:", "", "| System | " + " | ".join(res["types"]) + " |",
              "|---|" + "---|" * len(res["types"])]
    for name, m in res["systems"].items():
        lines.append(f"| {name} | " + " | ".join(f"{m['accuracy_by_type'].get(t, 0):.1%}" for t in res["types"]) + " |")
    lines += ["", "Judge check: on questions whose reference answer is a single number, the deterministic numeric "
                  "check (within 1%, unit scale allowed) and the LLM judge agree on:", ""]
    for name, m in res["systems"].items():
        if m["judge_numeric_agreement"] is not None:
            lines.append(f"- {name}: {m['judge_numeric_agreement']:.1%} of {m['numeric_questions']} numeric questions "
                         f"(numeric-check accuracy {m['numeric_accuracy']:.1%})")
    for name, m in res["systems"].items():
        if m.get("judge_errors"):
            lines.append(f"- {name}: {m['judge_errors']} answers could not be graded (judge call failed); "
                         "they count as wrong above. Re-run with the same --out to grade them.")
    lines += ["", "Cost is the API-equivalent cost the Claude Agent SDK reports (Anthropic list prices), "
                  "excluding the judge."]
    return "\n".join(lines) + "\n"


async def main_async(args: argparse.Namespace) -> None:
    args.out.mkdir(parents=True, exist_ok=True)
    questions = pick(load_questions(), args.limit, args.seed)
    store = FilingStore()
    backend = AgentSDKBackend()
    judge = Judge(backend)
    tracer = Tracer(args.out / "trace.jsonl")
    systems = {}
    for system in args.systems:
        with tracer.span("eval_system", system=system):
            preds = await run_system(system, questions, args.out, backend, judge, store, tracer, args.concurrency)
        systems[system] = summarize(questions, preds)
    res = {"run_at": time.strftime("%Y-%m-%d %H:%M"), "n_questions": len(questions), "sampled": bool(args.limit),
           "seed": args.seed, "types": sorted({q["question_type"] for q in questions}), "systems": systems}
    (args.out / "results.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    (args.out / "results.md").write_text(render(res), encoding="utf-8")
    print(render(res))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--systems", default="agent-haiku", type=lambda s: [x.strip() for x in s.split(",")])
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--seed", type=int, default=3)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--out", type=Path, default=ROOT / "runs" / "smoke")
    asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    main()
