"""Filing store: turns each filing PDF into page texts and searches them.

Pages are extracted once with PyMuPDF and cached as JSON. Search is BM25 over pages within
one filing: no embeddings or vector database, so results are deterministic and the eval
measures the agent, not a retrieval service. Page numbers are 0-based, matching
FinanceBench's `evidence_page_num`.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PDF_DIR = ROOT / "data" / "pdfs"
CACHE_DIR = ROOT / "data" / "cache" / "pages"
DOC_INFO = ROOT / "data" / "financebench" / "financebench_document_information.jsonl"

STOP = set("a an and are as at be by for from has have in is it its of on or that the this to was were "
           "with which what how did does do".split())


def tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOP]


def clean(text: str) -> str:
    """PDF text comes with one token per line; join it back into readable lines."""
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


@dataclass(frozen=True)
class DocInfo:
    doc_name: str
    company: str
    doc_type: str
    doc_period: int


def load_doc_info(path: Path = DOC_INFO) -> dict[str, DocInfo]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            out[d["doc_name"]] = DocInfo(d["doc_name"], d["company"], str(d["doc_type"]), int(d["doc_period"]))
    return out


def extract_pages(pdf_path: Path) -> list[str]:
    import pymupdf

    with pymupdf.open(pdf_path) as doc:
        return [clean(page.get_text()) for page in doc]


class Filing:
    def __init__(self, name: str, pages: list[str]) -> None:
        self.name, self.pages = name, pages
        self._toks = [tokenize(p) for p in pages]
        self._df = Counter(t for toks in self._toks for t in set(toks))
        self._avgdl = sum(map(len, self._toks)) / max(len(pages), 1)

    def search(self, query: str, k: int = 5, k1: float = 1.2, b: float = 0.75) -> list[tuple[int, float]]:
        q = tokenize(query)
        n = len(self.pages)
        scored = []
        for i, toks in enumerate(self._toks):
            if not toks:
                continue
            tf = Counter(toks)
            s = 0.0
            for t in q:
                if t in tf:
                    idf = math.log(1 + (n - self._df[t] + 0.5) / (self._df[t] + 0.5))
                    s += idf * tf[t] * (k1 + 1) / (tf[t] + k1 * (1 - b + b * len(toks) / (self._avgdl or 1)))
            if s > 0:
                scored.append((i, s))
        scored.sort(key=lambda x: -x[1])
        return scored[:k]

    def snippet(self, page: int, query: str, width: int = 300) -> str:
        text = self.pages[page]
        terms = [t for t in tokenize(query) if len(t) > 2]
        low = text.lower()
        hits = [low.find(t) for t in terms if low.find(t) >= 0]
        start = max(min(hits) - width // 3, 0) if hits else 0
        return text[start:start + width].replace("\n", " ")


class FilingStore:
    def __init__(self, pdf_dir: Path = PDF_DIR, cache_dir: Path | None = CACHE_DIR,
                 doc_info: dict[str, DocInfo] | None = None) -> None:
        self.pdf_dir, self.cache_dir = pdf_dir, cache_dir
        self.info = doc_info if doc_info is not None else load_doc_info()
        if cache_dir:
            cache_dir.mkdir(parents=True, exist_ok=True)

    def list_filings(self, company: str) -> list[DocInfo]:
        """Case-insensitive match on company name; also matches partial names ("lockheed")."""
        c = company.lower().strip()
        hits = [d for d in self.info.values() if (c in d.company.lower() or d.company.lower() in c)
                and self.available(d.doc_name)]
        return sorted(hits, key=lambda d: (d.doc_period, d.doc_type, d.doc_name))

    def available(self, doc_name: str) -> bool:
        """Only filings we can open are listed (the corpus is the 84 FinanceBench open-source docs)."""
        return ((self.pdf_dir / f"{doc_name}.pdf").exists()
                or bool(self.cache_dir and (self.cache_dir / f"{doc_name}.json").exists()))

    @lru_cache(maxsize=64)
    def get(self, doc_name: str) -> Filing:
        cache = self.cache_dir / f"{doc_name}.json" if self.cache_dir else None
        if cache and cache.exists():
            pages = json.loads(cache.read_text(encoding="utf-8"))
        else:
            pdf = self.pdf_dir / f"{doc_name}.pdf"
            if not pdf.exists():
                raise FileNotFoundError(f"no filing named {doc_name}")
            pages = extract_pages(pdf)
            if cache:
                cache.write_text(json.dumps(pages), encoding="utf-8")
        return Filing(doc_name, pages)
