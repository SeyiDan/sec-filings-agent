"""Safe arithmetic for the agent, so it never does math in its head.

Only numbers, + - * / ** %, parentheses and a few functions are allowed; anything else
(names, attribute access, calls to other functions) is rejected before evaluation.
Every intermediate result is checked for size, so a short expression cannot freeze the process.
"""

from __future__ import annotations

import ast
import math
import operator
import re

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {"abs": abs, "round": round, "min": min, "max": max, "sqrt": math.sqrt, "log": math.log}
MAX_ABS = 1e100  # far beyond any financial figure; keeps big-integer math from running away


class CalcError(ValueError):
    pass


def _check(value: float) -> float:
    if isinstance(value, complex):
        raise CalcError("result is not a real number")
    if abs(value) > MAX_ABS:
        raise CalcError("number too large")
    return value


def _eval(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return _check(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow):
            if abs(right) > 100:
                raise CalcError("exponent too large")
            if left != 0 and abs(right) * math.log10(abs(left)) > 100:  # result would exceed MAX_ABS
                raise CalcError("number too large")
        return _check(_BIN[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _check(_UNARY[type(node.op)](_eval(node.operand)))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
        return _check(_FUNCS[node.func.id](*[_eval(a) for a in node.args]))
    raise CalcError(f"not allowed: {ast.dump(node)[:80]}")


def _strip_thousands(expression: str) -> str:
    """Drop thousands separators ("1,577.5") but keep commas between function arguments ("max(1, 234)").

    Comma-grouped digits ("1,234,567") are joined, except when they open a function's argument
    list ("max(1,234)") or follow another comma with no space ("max(5,1,234)"); there the commas
    separate arguments. "(1,577 - 1,373)" and "max(1, 1,577)" are still read as thousands.
    """
    def repl(m: re.Match) -> str:
        before = expression[: m.start()]
        if re.search(r"[A-Za-z_]\w*\(\s*$", before) or before.endswith(","):
            return m.group(0)
        return m.group(0).replace(",", "")

    return re.sub(r"\d{1,3}(?:,\d{3})+(?![\d,])", repl, expression)


def calculate(expression: str) -> float:
    expr = _strip_thousands(expression).replace("$", "").strip()
    if len(expr) > 500:
        raise CalcError("expression too long")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise CalcError(f"syntax error: {exc.msg}") from exc
    try:
        return float(_eval(tree))
    except CalcError:
        raise
    except ZeroDivisionError as exc:
        raise CalcError("division by zero") from exc
    except (ValueError, TypeError, OverflowError) as exc:  # log(0), sqrt(-1), min(), round(1, 2, 3), ...
        raise CalcError(f"{type(exc).__name__}: {exc}") from exc
