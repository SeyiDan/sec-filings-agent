"""Grading free-form answers against FinanceBench's reference answers.

Two graders, so each can check the other:
  - `numeric_match`: deterministic. For questions whose reference answer is a single number,
    correct if the answer contains a number within 1% of it (also accepting the same number
    expressed in a different unit scale, e.g. 1.577 billion vs 1577 million).
  - `Judge`: an LLM grader (Claude Sonnet) that compares the answer with the reference answer
    and its justification. Used for every question, since most answers are text.
The eval reports how often the two agree on the questions where both apply.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .llm import LLMBackend

# A minus sign counts only when it is not between two numbers, so "2022-2023" is two numbers, not 2022 and -2023.
NUM_RE = re.compile(r"(?<![\d.])-?\(?\$?\s?\d[\d,]*\.?\d*\)?")
YEAR_RE = re.compile(r"(19|20)\d\d")


def parse_numbers(text: str, skip_years: bool = False, keep: float | None = None) -> list[float]:
    """Numbers in the text. With skip_years, bare four-digit years (1900-2099, no $ or decimals) are
    left out, except one equal to `keep`."""
    out = []
    for m in NUM_RE.findall(text or ""):
        if skip_years and YEAR_RE.fullmatch(m.strip()) and float(m.strip()) != keep:
            continue
        neg = m.strip().startswith("-") or (m.strip().startswith("(") and m.strip().endswith(")"))
        digits = re.sub(r"[^\d.]", "", m)
        if not digits or digits == ".":
            continue
        try:
            val = float(digits)
        except ValueError:
            continue
        out.append(-val if neg else val)
    return out


def single_reference_number(answer: str) -> float | None:
    """The reference answer's number, if it is essentially one number ("$1577.00", "0.4%", "1.33")."""
    stripped = re.sub(r"[\s$%,()-]|usd|million|billion|percent|times|x", "", answer.lower())
    if not re.fullmatch(r"\d+\.?\d*", stripped or ""):
        return None
    nums = parse_numbers(answer)
    return nums[0] if len(nums) == 1 else None


def numeric_match(reference: float, answer: str, rel_tol: float = 0.01) -> bool:
    """True if a number in the answer is within rel_tol of the reference, allowing unit scale changes.

    Years such as "FY2019" are ignored unless they equal the reference exactly, so a year in the
    text cannot match a figure by accident.
    """
    nums = parse_numbers(answer, skip_years=True, keep=reference)
    for n in nums:
        for scale in (1, 1e3, 1e-3, 1e6, 1e-6, 100, 0.01):
            cand = n * scale
            if reference == 0:
                if abs(cand) < 1e-9:
                    return True
            elif abs(cand - reference) <= rel_tol * abs(reference):
                return True
    return False


JUDGE_PROMPT = """You grade answers to financial questions about company filings.
You get the question, the reference answer written by a financial analyst, the analyst's justification,
and a candidate answer. Decide whether the candidate answer is correct.

Rules:
- Numbers: correct if they match the reference after reasonable rounding (within about 1%) and in a
  compatible unit (1.58 billion matches 1577 million).
- Text answers: correct if they reach the same conclusion and contain the key facts of the reference.
  Extra correct detail is fine. A contradicting fact or a different conclusion makes it incorrect.
- A candidate that says the information was not found, or refuses, is incorrect.
- Judge only against the reference; do not use your own knowledge of the company."""

JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"correct": {"type": "boolean"}, "reason": {"type": "string"}},
    "required": ["correct", "reason"],
    "additionalProperties": False,
}


@dataclass
class Grade:
    correct: bool | None
    reason: str
    cost_usd: float = 0.0
    error: str | None = None


class Judge:
    def __init__(self, backend: LLMBackend, model: str = "sonnet", effort: str | None = "low") -> None:
        self.backend, self.model, self.effort = backend, model, effort

    async def grade(self, question: str, reference: str, justification: str, candidate: str) -> Grade:
        if not candidate.strip():
            return Grade(False, "empty answer")
        prompt = (f"QUESTION:\n{question}\n\nREFERENCE ANSWER:\n{reference}\n\nJUSTIFICATION:\n"
                  f"{justification or '(none)'}\n\nCANDIDATE ANSWER:\n{candidate}")
        res = await self.backend.complete(model=self.model, system=JUDGE_PROMPT, prompt=prompt,
                                          schema=JUDGE_SCHEMA, effort=self.effort)
        if not res.ok or not isinstance(res.data.get("correct"), bool):
            return Grade(None, "", res.cost_usd, res.error or "bad judge output")
        return Grade(res.data["correct"], str(res.data.get("reason", ""))[:600], res.cost_usd)
