"""Paired comparisons between eval setups (exact McNemar test), from saved predictions.

    python scripts/significance.py runs/full

For each pair of setups, it counts the questions only one of them got right and gives the
two-sided exact McNemar p-value: the chance of a split at least that lopsided if the two
setups were equally accurate. Uses only the saved pred_*.jsonl files; no model calls.
"""

from __future__ import annotations

import argparse
import itertools
import json
from math import comb
from pathlib import Path


def mcnemar_exact(only_a: int, only_b: int) -> float:
    n = only_a + only_b
    if n == 0:
        return 1.0
    k = min(only_a, only_b)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n)


def load(run_dir: Path) -> dict[str, dict[str, bool]]:
    out = {}
    for f in sorted(run_dir.glob("pred_*.jsonl")):
        recs = [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]
        out[f.stem.removeprefix("pred_")] = {r["id"]: bool(r["judge_correct"]) for r in recs}
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dir", type=Path)
    systems = load(ap.parse_args().run_dir)
    print("| Setup A | Setup B | Questions | Only A right | Only B right | Exact McNemar p |")
    print("|---|---|---|---|---|---|")
    for a, b in itertools.combinations(systems, 2):
        ids = systems[a].keys() & systems[b].keys()
        only_a = sum(1 for i in ids if systems[a][i] and not systems[b][i])
        only_b = sum(1 for i in ids if systems[b][i] and not systems[a][i])
        print(f"| {a} | {b} | {len(ids)} | {only_a} | {only_b} | {mcnemar_exact(only_a, only_b):.3f} |")


if __name__ == "__main__":
    main()
