"""Download the FinanceBench open-source questions and the filings they cite (about 160 MB).

    python scripts/download_data.py

Source: https://github.com/patronus-ai/financebench (Patronus AI). Files already present are skipped.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://raw.githubusercontent.com/patronus-ai/financebench/main"
DATA = ROOT / "data" / "financebench"
PDFS = ROOT / "data" / "pdfs"


def fetch(client: httpx.Client, url: str, dest: Path) -> None:
    if dest.exists() and dest.stat().st_size > 0:
        return
    r = client.get(url)
    r.raise_for_status()
    dest.write_bytes(r.content)
    print(f"downloaded {dest.name} ({len(r.content) / 1e6:.1f} MB)")


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    PDFS.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=120, follow_redirects=True) as client:
        for name in ("financebench_open_source.jsonl", "financebench_document_information.jsonl"):
            fetch(client, f"{BASE}/data/{name}", DATA / name)
        questions = [json.loads(x) for x in (DATA / "financebench_open_source.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        docs = sorted({q["doc_name"] for q in questions} | {e["doc_name"] for q in questions for e in q["evidence"]})
        for d in docs:
            fetch(client, f"{BASE}/pdfs/{d}.pdf", PDFS / f"{d}.pdf")
    print(f"{len(questions)} questions, {len(docs)} filings ready")


if __name__ == "__main__":
    main()
