"""Safe Decimal arithmetic calculator tool (v2 prerequisite for v3).

Supports strictly whitelisted operators (+, -, *, /, unary +/-, parentheses)
and functions (min, max, floor, ceil, round_up) using AST parsing.
"""

from __future__ import annotations

import ast
import operator
from collections.abc import Callable
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation

_BIN_OPS: dict[type[ast.operator], Callable[[Decimal, Decimal], Decimal]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}

_UNARY_OPS: dict[type[ast.unaryop], Callable[[Decimal], Decimal]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _fn_min(*args: Decimal) -> Decimal:
    if not args:
        raise ValueError("min() requires at least one argument")
    return min(args)


def _fn_max(*args: Decimal) -> Decimal:
    if not args:
        raise ValueError("max() requires at least one argument")
    return max(args)


def _fn_floor(x: Decimal) -> Decimal:
    return x.to_integral_value(rounding=ROUND_FLOOR)


def _fn_ceil(x: Decimal) -> Decimal:
    return x.to_integral_value(rounding=ROUND_CEILING)


def _fn_round_up(x: Decimal, digits: Decimal = Decimal(0)) -> Decimal:
    d = int(digits)
    if d < 0 or d > 10:
        raise ValueError("round_up digits must be between 0 and 10")
    exp = Decimal(1) if d == 0 else Decimal(f"1e-{d}")
    return x.quantize(exp, rounding=ROUND_CEILING)


_FUNCTIONS: dict[str, Callable[..., Decimal]] = {
    "min": _fn_min,
    "max": _fn_max,
    "floor": _fn_floor,
    "ceil": _fn_ceil,
    "round_up": _fn_round_up,
}


def _eval_node(node: ast.AST) -> Decimal:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise TypeError(f"Unsupported constant type: {type(node.value).__name__}")
        try:
            return Decimal(str(node.value))
        except InvalidOperation as e:
            raise ValueError(f"Invalid numeric literal: {node.value}") from e
    if isinstance(node, ast.BinOp):
        op_fn = _BIN_OPS.get(type(node.op))
        if op_fn is None:
            raise ValueError(f"Operator '{type(node.op).__name__}' is not allowed.")
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Div) and right == Decimal(0):
            raise ValueError("Division by zero.")
        return op_fn(left, right)
    if isinstance(node, ast.UnaryOp):
        u_fn = _UNARY_OPS.get(type(node.op))
        if u_fn is None:
            raise ValueError(f"Unary operator '{type(node.op).__name__}' is not allowed.")
        return u_fn(_eval_node(node.operand))
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.keywords:
            raise ValueError("Only direct whitelisted function calls without keyword args are permitted.")
        fn = _FUNCTIONS.get(node.func.id)
        if fn is None:
            raise ValueError(f"Function '{node.func.id}' is not whitelisted. Allowed: {sorted(_FUNCTIONS.keys())}")
        args = [_eval_node(a) for a in node.args]
        return fn(*args)
    raise ValueError(f"Disallowed AST expression element: {type(node).__name__}")


def evaluate_expression(expression: str) -> Decimal:
    """Safely evaluate a mathematical expression in exact Decimal arithmetic."""
    cleaned = expression.strip()
    if not cleaned or len(cleaned) > 500:
        raise ValueError("Expression must be 1..500 characters.")
    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError as e:
        raise ValueError(f"Invalid syntax in expression: {e}") from e
    return _eval_node(tree)
