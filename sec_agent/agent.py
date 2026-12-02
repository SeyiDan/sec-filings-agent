"""The filings analyst agent: a finance question in, an answer with cited pages out.

The agent (Claude in the Claude Agent SDK) works only through four MCP tools:

  list_filings    -> which filings exist for a company (10-K, 10-Q, 8-K, earnings release, year)
  search_filing   -> BM25 search over one filing's pages; returns page numbers and snippets
  read_page       -> the full text of one page
  calculate       -> safe arithmetic, so the model never does math in its head

Guard rails in code:
  - a tool-call budget per question; past it, tools tell the agent to answer now
  - the agent may answer "not_found" instead of guessing; that is scored separately
  - cited pages are checked against pages the agent actually read; unread citations are dropped

Usage:
    python -m sec_agent.agent "What is 3M's FY2018 capital expenditure in USD millions?"
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
import uuid
from pathlib import Path
from typing import Any

from .calculator import CalcError, calculate
from .filings import FilingStore
from .llm import MODELS
from .tracing import Tracer

ROOT = Path(__file__).resolve().parent.parent

SYSTEM_PROMPT = """You are a financial analyst answering questions from a company's SEC filings and earnings documents.
Work in steps:
1. Identify the company, the period and what is being asked. Call list_filings to see the documents.
2. Pick the filing that covers the period. Use search_filing with specific terms (line-item names such as
   "capital expenditures", "total current assets", statement names such as "consolidated statements of cash flows").
3. Call read_page on the most promising pages. Read the actual table before using a number; check the units
   (thousands vs millions) and the column for the right year.
4. Use calculate for every computation, even simple ones.
5. Answer concisely, in the units and rounding the question asks for. Cite the pages you used.
6. If the filings do not contain what you need after a reasonable search, set status to not_found rather than
   guessing. A wrong number is worse than an honest "not found".
Never use numbers from memory; only from pages you read."""

OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["answered", "not_found"]},
        "answer": {"type": "string"},
        "evidence": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"doc_name": {"type": "string"}, "page": {"type": "integer"}},
                "required": ["doc_name", "page"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["status", "answer", "evidence"],
    "additionalProperties": False,
}


def _text(payload: Any, is_error: bool = False) -> dict[str, Any]:
    text = payload if isinstance(payload, str) else json.dumps(payload, indent=1)
    out: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if is_error:
        out["is_error"] = True
    return out


class AnalystSession:
    """Per-question state shared by the tools: the store, the budget and what was read."""

    def __init__(self, store: FilingStore, tracer: Tracer, max_tool_calls: int = 16,
                 page_chars: int = 5000) -> None:
        self.store, self.tracer = store, tracer
        self.max_tool_calls, self.page_chars = max_tool_calls, page_chars
        self.calls = 0
        self.pages_read: set[tuple[str, int]] = set()
        self.docs_listed: list[str] = []

    def _spend(self) -> dict[str, Any] | None:
        self.calls += 1
        if self.calls > self.max_tool_calls:
            return _text(f"Tool budget used up ({self.max_tool_calls} calls). Give your final answer now, "
                         "or status not_found.", is_error=True)
        return None

    # The tool bodies are plain methods so tests can call them without the SDK.
    def list_filings(self, company: str) -> dict[str, Any]:
        if (stop := self._spend()):
            return stop
        docs = self.store.list_filings(company)
        if not docs:
            return _text(f"No filings found for '{company}'. Try a shorter or alternative company name.",
                         is_error=True)
        self.docs_listed = [d.doc_name for d in docs]
        return _text([{"doc_name": d.doc_name, "type": d.doc_type, "period": d.doc_period} for d in docs])

    def search_filing(self, doc_name: str, query: str, k: int = 5) -> dict[str, Any]:
        if (stop := self._spend()):
            return stop
        try:
            filing = self.store.get(doc_name)
        except FileNotFoundError:
            return _text(f"No filing named {doc_name}. Use a doc_name from list_filings.", is_error=True)
        hits = filing.search(query, k=min(max(int(k), 1), 8))
        if not hits:
            return _text("No matching pages. Try other terms (e.g. the exact line-item name).")
        return _text([{"page": p, "score": round(s, 2), "snippet": filing.snippet(p, query)} for p, s in hits])

    def read_page(self, doc_name: str, page: int) -> dict[str, Any]:
        if (stop := self._spend()):
            return stop
        try:
            filing = self.store.get(doc_name)
        except FileNotFoundError:
            return _text(f"No filing named {doc_name}.", is_error=True)
        try:
            page = int(page)
        except (TypeError, ValueError):
            return _text(f"Page must be a whole number, got {page!r}.", is_error=True)
        if not 0 <= page < len(filing.pages):
            return _text(f"Page {page} out of range; {doc_name} has pages 0-{len(filing.pages) - 1}.", is_error=True)
        self.pages_read.add((doc_name, page))
        text = filing.pages[page]
        if len(text) > self.page_chars:
            text = text[: self.page_chars] + "\n[page truncated]"
        return _text(f"{doc_name}, page {page}:\n{text}")

    def calculate(self, expression: str) -> dict[str, Any]:
        if (stop := self._spend()):
            return stop
        try:
            return _text(f"{expression} = {calculate(expression):.6g}")
        except CalcError as exc:
            return _text(f"calculator error: {exc}", is_error=True)

    def build_server(self):
        from claude_agent_sdk import create_sdk_mcp_server, tool

        s = self

        @tool("list_filings", "List the filings available for a company (doc_name, type, fiscal period).",
              {"company": str})
        async def list_filings(args):
            with s.tracer.span("tool.list_filings", company=args.get("company")):
                return s.list_filings(args["company"])

        @tool("search_filing", "Search one filing's pages for terms. Returns page numbers with snippets.",
              {"type": "object", "properties": {"doc_name": {"type": "string"}, "query": {"type": "string"},
                                                "k": {"type": "integer"}},
               "required": ["doc_name", "query"]})
        async def search_filing(args):
            with s.tracer.span("tool.search_filing", doc=args.get("doc_name"), query=args.get("query")):
                return s.search_filing(args["doc_name"], args["query"], args.get("k") or 5)

        @tool("read_page", "Read the full text of one page of a filing (pages are numbered from 0).",
              {"doc_name": str, "page": int})
        async def read_page(args):
            with s.tracer.span("tool.read_page", doc=args.get("doc_name"), page=args.get("page")):
                return s.read_page(args["doc_name"], args["page"])

        @tool("calculate", "Evaluate an arithmetic expression, e.g. (1577 - 1373) / 1373 * 100.",
              {"expression": str})
        async def calc(args):
            with s.tracer.span("tool.calculate"):
                return s.calculate(args["expression"])

        return create_sdk_mcp_server(name="filings", version="0.1.0",
                                     tools=[list_filings, search_filing, read_page, calc])


def ground_evidence(final: dict[str, Any], pages_read: set[tuple[str, int]]) -> dict[str, Any]:
    """Keep only cited pages the agent actually read."""
    kept, dropped = [], []
    for e in final.get("evidence", []):
        key = (str(e.get("doc_name")), int(e.get("page", -1)))
        (kept if key in pages_read else dropped).append({"doc_name": key[0], "page": key[1]})
    return {**final, "evidence": kept, "unread_citations_dropped": dropped}


async def answer_question(question: str, *, model: str = "sonnet", store: FilingStore | None = None,
                          tracer: Tracer | None = None, max_tool_calls: int = 16, max_turns: int = 30,
                          effort: str | None = "medium", cli_path: str | None = None) -> dict[str, Any]:
    from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, ToolUseBlock, query

    store = store or FilingStore()
    tracer = tracer or Tracer(ROOT / "runs" / "traces" / f"agent-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.jsonl")
    session = AnalystSession(store, tracer, max_tool_calls=max_tool_calls)
    opts = ClaudeAgentOptions(
        model=MODELS.get(model, model),
        system_prompt=SYSTEM_PROMPT,
        tools=[],
        mcp_servers={"filings": session.build_server()},
        allowed_tools=["mcp__filings__list_filings", "mcp__filings__search_filing",
                       "mcp__filings__read_page", "mcp__filings__calculate"],
        setting_sources=[],
        strict_mcp_config=True,  # only the filings server; none of the user's own MCP servers
        env={"ENABLE_CLAUDEAI_MCP_SERVERS": "false"},
        max_turns=max_turns,
        output_format={"type": "json_schema", "schema": OUTPUT_SCHEMA},
        effort=effort,
        cli_path=cli_path,
    )
    tool_calls: list[str] = []
    result: Any = None
    start = time.perf_counter()
    error = None
    with tracer.span("agent_question", model=model) as out:
        try:
            async for msg in query(prompt=question, options=opts):
                if isinstance(msg, AssistantMessage):
                    tool_calls += [b.name.split("__")[-1] for b in msg.content if isinstance(b, ToolUseBlock)]
                elif isinstance(msg, ResultMessage):
                    result = msg
        except Exception as exc:  # CLI/process failure: record and return a failed answer
            error = f"{type(exc).__name__}: {exc}"[:500]
        final = getattr(result, "structured_output", None)
        if not final:
            error = error or f"no structured output ({getattr(result, 'subtype', 'no result')})"
            final = {"status": "error", "answer": "", "evidence": []}
        grounded = ground_evidence(final, session.pages_read)
        usage = getattr(result, "usage", None) or {}
        record = {
            **grounded,
            "model": model,
            "error": error,
            "tool_calls": tool_calls,
            "n_tool_calls": session.calls,
            "pages_read": sorted([list(p) for p in session.pages_read]),
            "cost_usd": getattr(result, "total_cost_usd", None) or 0.0,
            "turns": getattr(result, "num_turns", None),
            "latency_ms": (time.perf_counter() - start) * 1000,
            "input_tokens": int(usage.get("input_tokens", 0)) + int(usage.get("cache_read_input_tokens", 0))
            + int(usage.get("cache_creation_input_tokens", 0)),
            "output_tokens": int(usage.get("output_tokens", 0)),
        }
        out.update({k: record[k] for k in ("error", "n_tool_calls", "cost_usd", "turns")}, status=record["status"])
    return record


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("question")
    ap.add_argument("--model", default="sonnet")
    args = ap.parse_args()
    print(json.dumps(asyncio.run(answer_question(args.question, model=args.model)), indent=2))


if __name__ == "__main__":
    main()
