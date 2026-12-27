"""Read-only real counterexample probing & catalog lookup for failed Lean steps."""
from __future__ import annotations

import ast
import itertools
import math
import operator
import re
from typing import Any

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {"abs": abs, "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "exp": math.exp}
_REL_RE = re.compile(r"^(.+?)\s*(≤|<=|≥|>=|≠|!=|=|<|>)\s*(.+)$")
_HAVE_PROP_RE = re.compile(r"\bhave\s+[A-Za-z_][A-Za-z0-9_']*\s*:\s*([^:=]+?)\s*:=")
_GRID_PTS = (-3.0, -2.0, -1.0, -0.5, 0.0, 0.5, 1.0, 2.0, 3.0)


def _normalize_lean_expr(text: str) -> str:
    s = (text or "").strip().replace("^", "**").replace("·", "*")
    s = re.sub(r"\|([^|]+)\|", r"abs(\1)", s)
    s = s.replace("Real.sqrt", "sqrt").replace("Real.sin", "sin").replace("Real.cos", "cos").replace("Real.exp", "exp")
    return s.strip()


def _parse_relation(text: str) -> tuple[str, str, str] | None:
    clean = (text or "").strip().strip("()")
    m = _REL_RE.match(clean)
    if not m:
        return None
    op = {"≤": "<=", "≥": ">=", "≠": "!="}.get(m.group(2), m.group(2))
    return _normalize_lean_expr(m.group(1)), op, _normalize_lean_expr(m.group(3))


def _eval_node(node: ast.AST, env: dict[str, float]) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, env)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id in env:
        return env[node.id]
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand, env))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left, right = _eval_node(node.left, env), _eval_node(node.right, env)
        if isinstance(node.op, ast.Pow) and abs(right) > 8:
            raise ValueError("exponent_too_large")
        return float(_BIN_OPS[type(node.op)](left, right))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and len(node.args) == 1:
        return float(_FUNCS[node.func.id](_eval_node(node.args[0], env)))
    raise ValueError("unsupported_ast")


def _extract_vars(expr_str: str) -> set[str]:
    tree = ast.parse(expr_str, mode="eval")
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id not in _FUNCS}


def _check_relation(op: str, lhs: float, rhs: float, tol: float = 1e-9) -> bool:
    if op == "<=":
        return lhs <= rhs + tol
    if op == "<":
        return lhs < rhs - tol
    if op == ">=":
        return lhs + tol >= rhs
    if op == ">":
        return lhs > rhs + tol
    if op == "=":
        return abs(lhs - rhs) <= tol
    if op == "!=":
        return abs(lhs - rhs) > tol
    return False


def _probe_numeric(target_rel: tuple[str, str, str], hyp_rels: list[tuple[str, str, str]]) -> dict[str, Any] | None:
    lhs_t = ast.parse(target_rel[0], mode="eval")
    rhs_t = ast.parse(target_rel[2], mode="eval")
    vars_set = _extract_vars(target_rel[0]) | _extract_vars(target_rel[2])
    parsed_hyps = []
    for hl, hop, hr in hyp_rels:
        try:
            parsed_hyps.append((ast.parse(hl, mode="eval"), hop, ast.parse(hr, mode="eval")))
            vars_set |= _extract_vars(hl) | _extract_vars(hr)
        except Exception:
            continue
    names = sorted(vars_set)
    if not (1 <= len(names) <= 4):
        return None
    pts = _GRID_PTS if len(names) <= 2 else (-2.0, -1.0, 0.0, 0.5, 1.0, 2.0)
    checked = 0
    for combo in itertools.product(pts, repeat=len(names)):
        if checked >= 600:
            break
        checked += 1
        env = dict(zip(names, combo))
        try:
            if any(not _check_relation(hop, _eval_node(hl, env), _eval_node(hr, env)) for hl, hop, hr in parsed_hyps):
                continue
            lv, rv = _eval_node(lhs_t, env), _eval_node(rhs_t, env)
            if not _check_relation(target_rel[1], lv, rv):
                pretty = {k: (int(v) if v.is_integer() else v) for k, v in env.items()}
                return {"assignment": pretty, "target": f"{target_rel[0]} {target_rel[1]} {target_rel[2]}", "lhs": round(lv, 6), "rhs": round(rv, 6)}
        except (ValueError, ZeroDivisionError, OverflowError):
            continue
    return None


def probe_real_counterexamples(goal_before_failure: dict[str, Any] | None, failed_step_snippet: str = "", question: str = "") -> dict[str, Any]:
    real_ces: list[dict[str, Any]] = []
    related: list[dict[str, Any]] = []
    target_text = str((goal_before_failure or {}).get("target") or "")
    if not target_text and (m := _HAVE_PROP_RE.search(failed_step_snippet or "")):
        target_text = m.group(1).strip()
    try:
        if (t_rel := _parse_relation(target_text)) is not None:
            hyps = [r for h in ((goal_before_failure or {}).get("hypotheses") or []) if (r := _parse_relation(str(h.get("type") or ""))) is not None]
            if (ce := _probe_numeric(t_rel, hyps)) is not None:
                real_ces.append(ce)
    except Exception:
        pass
    try:
        from app.ai.counterexamples import search_counterexamples
        cat = search_counterexamples(f"{question} {target_text}".strip(), limit=2)
        related = list(cat.get("items") or [])
    except Exception:
        related = []
    return {"real_counterexamples": real_ces, "related_counterexamples": related}
