"""Unit tests. None of them need the PDFs, the dataset or a Claude login."""

import json

import pytest

from sec_agent.agent import AnalystSession, ground_evidence
from sec_agent.calculator import CalcError, calculate
from sec_agent.evaluate import pick, summarize
from sec_agent.filings import DocInfo, Filing, FilingStore, clean
from sec_agent.grading import Judge, numeric_match, parse_numbers, single_reference_number
from sec_agent.llm import FakeBackend
from sec_agent.tracing import Tracer

PAGES = [
    "Annual report cover page. 3M Company.",
    "Consolidated Statement of Cash Flows (Millions) 2018 2017\nPurchases of property, plant and equipment (1,577) (1,373)",
    "Consolidated Balance Sheet. Total current assets 13,709",
]


@pytest.fixture
def store(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "ACME_2018_10K.json").write_text(json.dumps(PAGES))
    info = {"ACME_2018_10K": DocInfo("ACME_2018_10K", "Acme Corp", "10k", 2018),
            "ACME_2019_10K": DocInfo("ACME_2019_10K", "Acme Corp", "10k", 2019),  # listed, no file
            "OTHER_2018_10K": DocInfo("OTHER_2018_10K", "Other Inc", "10k", 2018)}
    return FilingStore(pdf_dir=tmp_path / "pdfs", cache_dir=cache, doc_info=info)


@pytest.fixture
def session(store, tmp_path):
    return AnalystSession(store, Tracer(tmp_path / "t.jsonl"), max_tool_calls=4)


def text_of(res):
    return res["content"][0]["text"]


# --- filings ---------------------------------------------------------------

def test_clean_collapses_blank_lines():
    assert clean("a  b\n\n\n c") == "a b\n c"


def test_bm25_ranks_cash_flow_page_first():
    f = Filing("x", PAGES)
    assert f.search("purchases of property plant equipment")[0][0] == 1
    assert f.search("nothing matches zzz") == []


def test_list_filings_is_case_insensitive_and_only_lists_available(store):
    assert [d.doc_name for d in store.list_filings("acme")] == ["ACME_2018_10K"]
    assert store.list_filings("unknown co") == []


def test_get_missing_filing_raises(store):
    with pytest.raises(FileNotFoundError):
        store.get("NOPE_2018_10K")


# --- calculator ------------------------------------------------------------

@pytest.mark.parametrize("expr,val", [("1,577 / 2", 788.5), ("(1577 - 1373) / 1373 * 100", 14.857975),
                                      ("max(1, 2)", 2), ("-$5 + 3", -2), ("round(2.345, 2)", 2.35)])
def test_calculate(expr, val):
    assert calculate(expr) == pytest.approx(val, rel=1e-6)


@pytest.mark.parametrize("expr", ["__import__('os')", "open('x')", "a + 1", "2 ** 1000", "1 / 0", "(1"])
def test_calculate_rejects_unsafe_or_bad(expr):
    with pytest.raises(CalcError):
        calculate(expr)


# --- agent tools -----------------------------------------------------------

def test_tools_search_read_and_track_pages(session):
    listed = json.loads(text_of(session.list_filings("Acme")))
    assert listed[0]["doc_name"] == "ACME_2018_10K"
    hits = json.loads(text_of(session.search_filing("ACME_2018_10K", "property plant equipment")))
    assert hits[0]["page"] == 1
    assert "1,577" in text_of(session.read_page("ACME_2018_10K", 1))
    assert session.pages_read == {("ACME_2018_10K", 1)}


def test_tools_report_errors(session):
    assert session.read_page("ACME_2018_10K", 99)["is_error"]
    assert session.search_filing("NOPE", "x")["is_error"]
    assert session.calculate("import os")["is_error"]


def test_tool_budget(session):
    for _ in range(4):
        session.calculate("1+1")
    res = session.calculate("1+1")
    assert res["is_error"] and "budget" in text_of(res)


def test_ground_evidence_drops_unread_pages():
    out = ground_evidence({"status": "answered", "answer": "x",
                           "evidence": [{"doc_name": "A", "page": 1}, {"doc_name": "A", "page": 7}]}, {("A", 1)})
    assert out["evidence"] == [{"doc_name": "A", "page": 1}]
    assert out["unread_citations_dropped"] == [{"doc_name": "A", "page": 7}]


# --- grading ---------------------------------------------------------------

def test_parse_numbers_handles_commas_dollars_and_parentheses():
    assert parse_numbers("$1,577.00 and (204) and -3.5%") == [1577.0, -204.0, -3.5]


@pytest.mark.parametrize("ref,num", [("$1577.00", 1577.0), ("0.4%", 0.4), ("1.33", 1.33),
                                     ("Yes, 3M is capital intensive", None), ("$8.70 and $9.10", None)])
def test_single_reference_number(ref, num):
    assert single_reference_number(ref) == num


@pytest.mark.parametrize("answer,ok", [("$1,577 million", True), ("1.577 billion", True), ("$1,580M", True),
                                       ("$1,373 million", False), ("not found", False)])
def test_numeric_match(answer, ok):
    assert numeric_match(1577.0, answer) is ok


async def test_judge_parses_output_and_handles_failures():
    good = Judge(FakeBackend(lambda m, p: {"correct": True, "reason": "matches"}))
    assert (await good.grade("q", "1577", "", "1,577")).correct is True
    assert (await good.grade("q", "1577", "", "  ")).correct is False  # empty answer, no call made
    bad = Judge(FakeBackend(lambda m, p: (_ for _ in ()).throw(RuntimeError("boom"))))
    g = await bad.grade("q", "1577", "", "1,577")
    assert g.correct is None and g.error


# --- eval summary ----------------------------------------------------------

def test_pick_is_stratified_and_deterministic():
    qs = [{"financebench_id": f"id{i}", "question_type": t} for i, t in enumerate("aaaabbbbcccc")]
    s1, s2 = pick(qs, 6, seed=1), pick(qs, 6, seed=1)
    assert s1 == s2 and sorted(q["question_type"] for q in s1) == list("aabbcc")


def test_summarize_rates():
    qs = [{"financebench_id": str(i)} for i in range(4)]
    base = dict(question_type="t", latency_ms=1000, cost_usd=0.01, n_tool_calls=3, read_evidence_page=True,
                read_evidence_doc=True, numeric_correct=None)
    preds = {"0": {**base, "status": "answered", "judge_correct": True, "numeric_correct": True},
             "1": {**base, "status": "answered", "judge_correct": False, "numeric_correct": True},
             "2": {**base, "status": "not_found", "judge_correct": False},
             "3": {**base, "status": "answered", "judge_correct": True, "read_evidence_page": False}}
    m = summarize(qs, preds)
    assert m["accuracy"] == 0.5 and m["not_found_rate"] == 0.25 and m["confidently_wrong_rate"] == 0.25
    assert m["accuracy_when_answered"] == pytest.approx(2 / 3)
    assert m["judge_numeric_agreement"] == 0.5 and m["read_evidence_page_rate"] == 0.75


# --- fixes from the code review ---------------------------------------------

@pytest.mark.parametrize("expr,val", [("(1,577 - 1,373) / 1,373 * 100", 14.857975), ("max(1,234)", 234),
                                      ("max(1, 1,577)", 1577), ("1,577,000 + 1", 1577001)])
def test_calculate_commas(expr, val):
    assert calculate(expr) == pytest.approx(val, rel=1e-6)


@pytest.mark.parametrize("expr", ["((((10**100)**100)**100)**100)%7", "10**200", "log(0)", "sqrt(-1)", "min()",
                                  "round(1, 2, 3)", "(-8)**0.5"])
def test_calculate_large_or_invalid_raise_calc_error(expr):
    with pytest.raises(CalcError):
        calculate(expr)


def test_read_page_rejects_non_numeric_page(session):
    assert session.read_page("ACME_2018_10K", "two")["is_error"]


def test_numeric_match_ignores_years_and_ranges():
    assert numeric_match(2000, "In FY2019 it was unknown") is False
    assert numeric_match(20, "FY2019 margin was 35%") is False
    assert numeric_match(2022, "in 2022") is True
    assert parse_numbers("2022-2023") == [2022.0, 2023.0]


def test_summarize_counts_judge_errors():
    qs = [{"financebench_id": "0"}]
    preds = {"0": dict(question_type="t", latency_ms=1, status="answered", judge_correct=None, numeric_correct=None)}
    assert summarize(qs, preds)["judge_errors"] == 1


def test_question_text_adds_company_only_when_missing():
    from sec_agent.evaluate import question_text
    assert question_text({"question": "What drove SG&A in FY2023?", "company": "Ulta Beauty"}).endswith(
        "(Company: Ulta Beauty)")
    for q, c in [("Is JnJ high growth?", "Johnson & Johnson"), ("Coca Cola's COGS?", "Coca-Cola"),
                 ("Does AMEX grow?", "American Express"), ("3M capex?", "3M")]:
        assert question_text({"question": q, "company": c}) == q
