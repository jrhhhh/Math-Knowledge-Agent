"""Bounded, AST-whitelisted SymPy symbolic math toolkit with algebraic self-verification.

Covers calculus (limits, derivatives, indefinite/definite integrals, Taylor series),
linear algebra (matrix invariants/eigenvalues/inverse, exact linear systems),
elementary ODEs (with checkodesol back-substitution), and exact equation solving.
Never calls Python eval() or sympy.sympify() on untrusted input strings.
"""
from __future__ import annotations

import ast
import atexit
import copy
import json
import math
import multiprocessing as mp
import os
import re
import threading
from collections import OrderedDict
from queue import Empty
from typing import Any

import sympy as s

from app.ai.exact_math import ExactMathError


class SymbolicTimeoutError(ExactMathError):
    """Raised when a bounded SymPy worker exceeds its wall-clock deadline."""

MAX_EXPRESSION_LENGTH = 240
MAX_AST_NODES = 96
MAX_MATRIX_DIM = 6
MAX_DERIV_ORDER = 6
MAX_SERIES_ORDER = 10

_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
_ALLOWED_FUNCTIONS: dict[str, Any] = {
    "sin": s.sin,
    "cos": s.cos,
    "tan": s.tan,
    "cot": s.cot,
    "sec": s.sec,
    "csc": s.csc,
    "asin": s.asin,
    "acos": s.acos,
    "atan": s.atan,
    "sinh": s.sinh,
    "cosh": s.cosh,
    "tanh": s.tanh,
    "exp": s.exp,
    "log": s.log,
    "ln": s.log,
    "sqrt": s.sqrt,
    "Abs": s.Abs,
    "abs": s.Abs,
    "factorial": s.factorial,
}
_ALLOWED_CONSTANTS: dict[str, Any] = {
    "pi": s.pi,
    "e": s.E,
    "E": s.E,
    "oo": s.oo,
    "inf": s.oo,
    "I": s.I,
}
_VALID_VARIABLES = {"x", "t", "y", "z", "u", "n", "k"}


def _provenance(operation: str, inputs: dict) -> dict:
    return {
        "tool_name": "bounded_sympy",
        "tool_version": "1.0.0",
        "sympy_version": s.__version__,
        "operation": operation,
        "input": inputs,
        "resource_limits": {
            "max_expression_length": MAX_EXPRESSION_LENGTH,
            "max_ast_nodes": MAX_AST_NODES,
            "max_matrix_dim": MAX_MATRIX_DIM,
            "max_derivative_order": MAX_DERIV_ORDER,
            "max_series_order": MAX_SERIES_ORDER,
        },
    }


def _validate_variable(variable: str) -> str:
    var = str(variable or "x").strip()
    if var not in _VALID_VARIABLES:
        raise ExactMathError(f"不支持的变量名：{var}（仅支持 {', '.join(sorted(_VALID_VARIABLES))}）。")
    return var


def normalize_symbolic_expression(expression: str, *, allow_func_names: set[str] | None = None) -> str:
    """Normalize Unicode math notation and safe implicit multiplication without touching function calls."""
    text = str(expression or "").strip()
    if not text:
        raise ExactMathError("表达式不能为空。")
    text = (
        text.replace("−", "-")
        .replace("－", "-")
        .replace("—", "-")
        .replace("＋", "+")
        .replace("×", "*")
        .replace("·", "*")
        .replace("÷", "/")
        .replace("（", "(")
        .replace("）", ")")
        .replace("，", ",")
        .replace("π", "pi")
        .replace("∞", "oo")
    )
    text = re.sub(r"√\s*\(", "sqrt(", text)
    text = re.sub(r"√([A-Za-z0-9]+)", r"sqrt(\1)", text)
    text = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+", lambda m: "**" + m.group().translate(_SUPERSCRIPTS), text)
    text = re.sub(r"\s+", "", text)
    text = text.replace("^", "**")

    # Insert explicit '*' for unambiguous implicit products:
    # 1) digit followed by letter or '(' -> 2x, 2sin(x), 3(x+1)
    text = re.sub(r"(?<=\d)(?=[A-Za-z(])", "*", text)
    # 2) ')' followed by digit, letter, or '(' -> (x+1)x, (x+1)(x-1), (x+1)2
    text = re.sub(r"(?<=\))(?=[0-9A-Za-z(])", "*", text)
    # 3) single-letter variable followed by '(' only when NOT an allowed function name
    protected = set(_ALLOWED_FUNCTIONS) | (allow_func_names or set())

    def _insert_var_paren(match: re.Match) -> str:
        ident = match.group(1)
        if ident in protected:
            return f"{ident}("
        if len(ident) == 1 and ident in _VALID_VARIABLES:
            return f"{ident}*("
        return f"{ident}("

    text = re.sub(r"\b([A-Za-z]+)\(", _insert_var_paren, text)
    if len(text) > MAX_EXPRESSION_LENGTH:
        raise ExactMathError(f"表达式长度不能超过 {MAX_EXPRESSION_LENGTH} 个字符。")
    return text


def parse_symbolic_expr(
    expression: str,
    variables: dict[str, s.Basic] | None = None,
    *,
    allow_infinity: bool = False,
    extra_calls: dict[str, Any] | None = None,
) -> tuple[str, s.Expr]:
    """Parse a mathematical expression via Python AST whitelist into a SymPy Expr."""
    extra_calls = extra_calls or {}
    normalized = normalize_symbolic_expression(expression, allow_func_names=set(extra_calls))
    try:
        tree = ast.parse(normalized, mode="eval")
    except SyntaxError as exc:
        raise ExactMathError("数学表达式语法无效，请检查括号与运算符（乘法建议写 *）。") from exc
    if sum(1 for _ in ast.walk(tree)) > MAX_AST_NODES:
        raise ExactMathError(f"表达式 AST 节点数超过上限（{MAX_AST_NODES}），请简化输入。")

    env_vars = dict(variables or {"x": s.Symbol("x", real=True)})
    call_table = {**_ALLOWED_FUNCTIONS, **extra_calls}

    def visit(node: ast.AST) -> s.Expr:
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            if not math.isfinite(node.value) or abs(node.value) > 10**9:
                raise ExactMathError("数值常数必须在 [-10^9, 10^9] 范围内。")
            return s.Rational(str(node.value))
        if isinstance(node, ast.Name):
            if node.id in env_vars:
                return env_vars[node.id]
            if node.id in _ALLOWED_CONSTANTS:
                val = _ALLOWED_CONSTANTS[node.id]
                if val is s.oo and not allow_infinity:
                    raise ExactMathError("当前表达式位置不支持无穷大符号 oo。")
                return val
            raise ExactMathError(f"不支持的符号或标识符：{node.id}。")
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            val = visit(node.operand)
            return -val if isinstance(node.op, ast.USub) else val
        if isinstance(node, ast.BinOp):
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                if right == 0:
                    raise ExactMathError("表达式包含除零。")
                return left / right
            if isinstance(node.op, ast.Pow):
                if right.is_Rational:
                    if abs(right) > 20 or right.q > 12:
                        raise ExactMathError("常数幂指数须为绝对值不超过 20、分母不超过 12 的有理数。")
                elif right.is_number and left.is_number:
                    raise ExactMathError("不支持无理数幂的超大数值展开。")
                return left**right
            raise ExactMathError("仅支持 + - * / ^(**) 运算。")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            fn_name = node.func.id
            if fn_name not in call_table:
                raise ExactMathError(f"不支持的函数调用：{fn_name}。")
            args = [visit(arg) for arg in node.args]
            if fn_name in extra_calls:
                return call_table[fn_name](*args)
            if len(args) != 1:
                raise ExactMathError(f"函数 {fn_name} 仅接受 1 个参数。")
            if fn_name == "factorial":
                if args[0].is_Integer and (args[0] < 0 or args[0] > 20):
                    raise ExactMathError("阶乘参数必须为 0 到 20 的整数。")
            return call_table[fn_name](args[0])
        raise ExactMathError("表达式包含不允许的语法结构。")

    expr = visit(tree.body)
    return normalized, expr


def _parse_bound_or_point(value: str | int | float, *, allow_infinity: bool = True) -> tuple[str, s.Expr]:
    text = str(value).strip()
    if text in {"+oo", "+inf", "∞", "+∞"}:
        text = "oo"
    elif text in {"-inf", "-∞"}:
        text = "-oo"
    return parse_symbolic_expr(text, variables={}, allow_infinity=allow_infinity)


def symbolic_differentiate(expression: str, variable: str = "x", order: int = 1) -> dict:
    """Compute exact symbolic n-th derivative using SymPy."""
    var_name = _validate_variable(variable)
    if not isinstance(order, int) or isinstance(order, bool) or not 1 <= order <= MAX_DERIV_ORDER:
        raise ExactMathError(f"求导阶数必须为 1 到 {MAX_DERIV_ORDER} 之间的整数。")
    sym = s.Symbol(var_name, real=True)
    normalized, expr = parse_symbolic_expr(expression, variables={var_name: sym})
    derivative = s.simplify(s.diff(expr, sym, order))
    return {
        **_provenance("symbolic_differentiate", {"expression": expression, "variable": var_name, "order": order}),
        "expression": normalized,
        "expression_latex": s.latex(expr),
        "variable": var_name,
        "order": order,
        "derivative": str(derivative),
        "derivative_latex": s.latex(derivative),
        "exact": True,
        "status": "computed",
        "evidence_type": "symbolic_math",
        "method": "bounded_sympy_diff",
        "assumptions": f"变量 {var_name} 为实数，在表达式有意义且可导的定义域内按 SymPy {s.__version__} 符号求导；不替代形式化证明。",
    }


def symbolic_limit(expression: str, variable: str = "x", point: str | int | float = "0", direction: str = "+-") -> dict:
    """Compute exact symbolic limit, checking both left and right limits for finite two-sided points."""
    var_name = _validate_variable(variable)
    if direction not in {"+-", "+", "-"}:
        raise ExactMathError("极限方向仅支持 '+-'（双侧）、'+'（右侧）或 '-'（左侧）。")
    sym = s.Symbol(var_name, real=True)
    normalized, expr = parse_symbolic_expr(expression, variables={var_name: sym})
    point_norm, pt = _parse_bound_or_point(point, allow_infinity=True)

    exists = True
    left_str: str | None = None
    right_str: str | None = None
    left_latex: str | None = None
    right_latex: str | None = None

    try:
        if pt in (s.oo, -s.oo):
            eff_dir = "-" if pt is s.oo else "+"
            val = s.limit(expr, sym, pt, dir=eff_dir)
            if isinstance(val, s.Limit):
                raise ExactMathError("受控符号引擎无法解析该极限的封闭结果。")
            if isinstance(val, s.AccumBounds):
                exists = False
                val_str = f"震荡不存在（聚点区间 {val}）"
                val_latex = r"\text{不存在（震荡）}"
            else:
                val = s.simplify(val)
                val_str = str(val)
                val_latex = s.latex(val)
        elif direction == "+-":
            left_val = s.limit(expr, sym, pt, dir="-")
            right_val = s.limit(expr, sym, pt, dir="+")
            if isinstance(left_val, s.Limit) or isinstance(right_val, s.Limit):
                raise ExactMathError("受控符号引擎无法解析该极限的封闭结果。")
            left_str, right_str = str(left_val), str(right_val)
            left_latex, right_latex = s.latex(left_val), s.latex(right_val)
            if isinstance(left_val, s.AccumBounds) or isinstance(right_val, s.AccumBounds):
                exists = False
                val_str = "不存在（在趋近点附近震荡）"
                val_latex = r"\text{不存在（震荡）}"
            else:
                diff_zero = (left_val == right_val) or (
                    left_val.is_finite and right_val.is_finite and s.simplify(left_val - right_val) == 0
                )
                if diff_zero:
                    val = s.simplify(right_val) if right_val.is_finite else right_val
                    val_str = str(val)
                    val_latex = s.latex(val)
                else:
                    exists = False
                    val_str = f"双侧极限不存在（左极限={left_str}，右极限={right_str}）"
                    val_latex = r"\text{不存在}"
        else:
            val = s.limit(expr, sym, pt, dir=direction)
            if isinstance(val, s.Limit):
                raise ExactMathError("受控符号引擎无法解析该单侧极限的封闭结果。")
            if isinstance(val, s.AccumBounds):
                exists = False
                val_str = f"单侧极限不存在（聚点区间 {val}）"
                val_latex = r"\text{不存在（震荡）}"
            else:
                val = s.simplify(val) if val.is_finite else val
                val_str = str(val)
                val_latex = s.latex(val)
    except ExactMathError:
        raise
    except Exception as exc:
        raise ExactMathError(f"符号极限计算失败：{type(exc).__name__}") from exc

    return {
        **_provenance("limit", {"expression": expression, "variable": var_name, "point": str(point), "direction": direction}),
        "expression": normalized,
        "expression_latex": s.latex(expr),
        "variable": var_name,
        "point": point_norm,
        "point_latex": s.latex(pt),
        "direction": direction,
        "exists": exists,
        "value": val_str,
        "value_latex": val_latex,
        "left_limit": left_str,
        "right_limit": right_str,
        "left_limit_latex": left_latex,
        "right_limit_latex": right_latex,
        "exact": True,
        "status": "computed",
        "evidence_type": "symbolic_math",
        "method": "bounded_sympy_limit",
        "assumptions": f"变量 {var_name} 为实数；有限点双侧极限均显式核验左/右极限一致性，依据 SymPy {s.__version__}。",
    }


def symbolic_integrate(
    expression: str,
    variable: str = "x",
    lower: str | int | float | None = None,
    upper: str | int | float | None = None,
) -> dict:
    """Compute exact symbolic indefinite or definite integral with differentiation back-check."""
    var_name = _validate_variable(variable)
    sym = s.Symbol(var_name, real=True)
    normalized, expr = parse_symbolic_expr(expression, variables={var_name: sym})

    if (lower is None) != (upper is None):
        raise ExactMathError("定积分必须同时提供 lower 与 upper；求不定积分时两者都留空。")

    if lower is None and upper is None:
        antideriv = s.integrate(expr, sym)
        if antideriv.has(s.Integral):
            raise ExactMathError("该函数在受控符号引擎中无初等原函数封闭形式。")
        antideriv_simplified = s.simplify(antideriv)
        # Verify by differentiating back!
        diff_check = s.simplify(s.diff(antideriv_simplified, sym) - expr) == 0
        if not diff_check:
            diff_check = s.simplify(s.trigsimp(s.diff(antideriv_simplified, sym) - expr)) == 0
        return {
            **_provenance("indefinite_integral", {"expression": expression, "variable": var_name}),
            "expression": normalized,
            "expression_latex": s.latex(expr),
            "variable": var_name,
            "antiderivative": str(antideriv_simplified),
            "antiderivative_latex": s.latex(antideriv_simplified),
            "verified_by_differentiation": bool(diff_check),
            "exact": True,
            "status": "computed",
            "evidence_type": "symbolic_math",
            "method": "bounded_sympy_integrate",
            "assumptions": f"变量 {var_name} 为实数，原函数省略积分常数 C；已执行求导回代核验（verified={diff_check}）。",
        }

    lo_norm, lo = _parse_bound_or_point(lower, allow_infinity=True)
    hi_norm, hi = _parse_bound_or_point(upper, allow_infinity=True)
    value = s.integrate(expr, (sym, lo, hi))
    if value.has(s.Integral):
        raise ExactMathError("该定积分在受控符号引擎中无法化为封闭形式。")
    if isinstance(value, s.Piecewise):
        raise ExactMathError("该定积分依赖额外参数分段条件，当前工具未展开分段证明。")
    value = s.simplify(value)
    antideriv = s.integrate(expr, sym)
    antideriv_str = None if antideriv.has(s.Integral) else str(s.simplify(antideriv))
    antideriv_latex = None if antideriv.has(s.Integral) else s.latex(s.simplify(antideriv))
    return {
        **_provenance("definite_integral", {"expression": expression, "variable": var_name, "lower": str(lower), "upper": str(upper)}),
        "expression": normalized,
        "expression_latex": s.latex(expr),
        "variable": var_name,
        "lower": lo_norm,
        "upper": hi_norm,
        "lower_latex": s.latex(lo),
        "upper_latex": s.latex(hi),
        "value": str(value),
        "value_latex": s.latex(value),
        "antiderivative": antideriv_str,
        "antiderivative_latex": antideriv_latex,
        "exact": True,
        "status": "computed",
        "evidence_type": "symbolic_math",
        "method": "bounded_sympy_definite_integrate",
        "assumptions": f"变量 {var_name} 为实数；若区间含奇点或无穷限请结合收敛判别核对原题条件，依据 SymPy {s.__version__}。",
    }


def symbolic_series(expression: str, variable: str = "x", point: str | int | float = "0", order: int = 5) -> dict:
    """Compute exact Taylor / Maclaurin series expansion up to bounded order."""
    var_name = _validate_variable(variable)
    if not isinstance(order, int) or isinstance(order, bool) or not 1 <= order <= MAX_SERIES_ORDER:
        raise ExactMathError(f"展开阶数必须是 1 到 {MAX_SERIES_ORDER} 之间的整数。")
    sym = s.Symbol(var_name, real=True)
    normalized, expr = parse_symbolic_expr(expression, variables={var_name: sym})
    point_norm, pt = _parse_bound_or_point(point, allow_infinity=False)
    try:
        expanded = s.series(expr, sym, x0=pt, n=order + 1)
    except Exception as exc:
        raise ExactMathError(f"无法在该点展开为泰勒级数：{type(exc).__name__}") from exc
    poly_part = expanded.removeO()
    return {
        **_provenance("series", {"expression": expression, "variable": var_name, "point": str(point), "order": order}),
        "expression": normalized,
        "expression_latex": s.latex(expr),
        "variable": var_name,
        "point": point_norm,
        "point_latex": s.latex(pt),
        "order": order,
        "polynomial_part": str(poly_part),
        "polynomial_latex": s.latex(poly_part),
        "series": str(expanded),
        "series_latex": s.latex(expanded),
        "exact": True,
        "status": "computed",
        "evidence_type": "symbolic_math",
        "method": "bounded_sympy_series",
        "assumptions": f"在 {var_name} = {point_norm} 附近展开至 {order} 阶（附带 Peano 余项），未证明收敛半径。",
    }


def _parse_matrix(matrix: list[list[Any]]) -> s.Matrix:
    if not isinstance(matrix, list) or not 1 <= len(matrix) <= MAX_MATRIX_DIM:
        raise ExactMathError(f"矩阵行数必须是 1 到 {MAX_MATRIX_DIM}。")
    cols = None
    parsed_rows = []
    for row in matrix:
        if not isinstance(row, list) or not 1 <= len(row) <= MAX_MATRIX_DIM:
            raise ExactMathError(f"矩阵列数必须是 1 到 {MAX_MATRIX_DIM}。")
        if cols is None:
            cols = len(row)
        elif len(row) != cols:
            raise ExactMathError("矩阵各行列数必须一致。")
        parsed_row = []
        for entry in row:
            _, val = parse_symbolic_expr(str(entry), variables={}, allow_infinity=False)
            parsed_row.append(val)
        parsed_rows.append(parsed_row)
    return s.Matrix(parsed_rows)


def symbolic_matrix_analysis(matrix: list[list[Any]]) -> dict:
    """Compute exact rank, RREF, determinant, trace, inverse, characteristic polynomial, and eigenvalues."""
    A = _parse_matrix(matrix)
    rows, cols = A.shape
    rref_mat, pivots = A.rref()
    rank = len(pivots)
    nullspace = [[str(v[i]) for i in range(cols)] for v in A.nullspace()]

    payload: dict[str, Any] = {
        **_provenance("matrix_analysis", {"matrix": matrix}),
        "shape": [rows, cols],
        "matrix": [[str(A[i, j]) for j in range(cols)] for i in range(rows)],
        "matrix_latex": s.latex(A),
        "rank": rank,
        "nullity": cols - rank,
        "rref": [[str(rref_mat[i, j]) for j in range(cols)] for i in range(rows)],
        "rref_latex": s.latex(rref_mat),
        "nullspace": nullspace,
        "exact": True,
        "status": "computed",
        "evidence_type": "symbolic_math",
        "method": "bounded_sympy_matrix",
    }

    if rows == cols:
        n = rows
        det = s.simplify(A.det())
        trace = s.simplify(A.trace())
        lam = s.Symbol("lambda")
        charpoly = A.charpoly(lam).as_expr()
        inv = A.inv() if det != 0 else None
        inv_check = bool(inv is not None and s.simplify(A * inv - s.eye(n)) == s.zeros(n))

        eigen_summary = []
        checks: dict[str, bool] = {"inverse_verified": inv_check if inv is not None else True}
        if n <= 4:
            eigen_dict = A.eigenvals()
            eigen_sum = sum(val * mult for val, mult in eigen_dict.items())
            eigen_prod = s.prod(val**mult for val, mult in eigen_dict.items())
            checks["trace_equals_eigen_sum"] = bool(s.simplify(eigen_sum - trace) == 0)
            checks["det_equals_eigen_product"] = bool(s.simplify(eigen_prod - det) == 0)
            eigen_summary = [
                {"value": str(val), "latex": s.latex(val), "multiplicity": int(mult)}
                for val, mult in eigen_dict.items()
            ]
        payload.update({
            "square": True,
            "determinant": str(det),
            "determinant_latex": s.latex(det),
            "trace": str(trace),
            "trace_latex": s.latex(trace),
            "symmetric": bool(A == A.T),
            "invertible": det != 0,
            "inverse": [[str(inv[i, j]) for j in range(n)] for i in range(n)] if inv is not None else None,
            "inverse_latex": s.latex(inv) if inv is not None else None,
            "charpoly": str(charpoly),
            "charpoly_latex": s.latex(charpoly),
            "eigenvalues": eigen_summary,
            "checks": checks,
            "assumptions": f"仅支持不超过 {MAX_MATRIX_DIM}×{MAX_MATRIX_DIM} 的精确有理/符号矩阵（特征值精确分解限 4 阶及以下）；已自动执行逆矩阵与迹/行列式核验。",
        })
    else:
        payload.update({
            "square": False,
            "assumptions": f"非方阵（{rows}×{cols}）仅计算秩、最简行阶梯形与零空间。",
        })
    return payload


def solve_linear_system(matrix_a: list[list[Any]], vector_b: list[Any]) -> dict:
    """Solve Ax = b exactly over Q/SymPy with explicit substitution verification."""
    A = _parse_matrix(matrix_a)
    rows, cols = A.shape
    if not isinstance(vector_b, list) or len(vector_b) != rows:
        raise ExactMathError(f"右端向量 b 长度必须与矩阵行数（{rows}）一致。")
    b_entries = [parse_symbolic_expr(str(v), variables={}, allow_infinity=False)[1] for v in vector_b]
    b = s.Matrix(b_entries)

    unknowns = s.symbols(" ".join(f"x{i + 1}" for i in range(cols)))
    if cols == 1:
        unknowns = (unknowns,)
    sol_set = s.linsolve((A, b), unknowns)
    augmented = A.row_join(b)
    rank_a = A.rank()
    rank_aug = augmented.rank()

    if not sol_set:
        return {
            **_provenance("solve_linear_system", {"matrix_a": matrix_a, "vector_b": vector_b}),
            "solution_type": "inconsistent",
            "rank_a": rank_a,
            "rank_augmented": rank_aug,
            "solutions": [],
            "solution_latex": r"\varnothing",
            "verified_substitution": bool(rank_a < rank_aug),
            "exact": True,
            "status": "computed",
            "evidence_type": "symbolic_math",
            "method": "bounded_sympy_linsolve",
            "assumptions": f"系数矩阵秩 {rank_a} < 增广矩阵秩 {rank_aug}，按 Rouché–Capelli 定理线性方程组无解。",
        }

    sol_tuple = next(iter(sol_set))
    sol_vec = s.Matrix(list(sol_tuple))
    residual = s.simplify(A * sol_vec - b)
    verified = residual == s.zeros(rows, 1)
    free_syms = sorted(sol_vec.free_symbols, key=lambda sym: sym.name)
    solution_type = "infinite" if free_syms else "unique"

    return {
        **_provenance("solve_linear_system", {"matrix_a": matrix_a, "vector_b": vector_b}),
        "solution_type": solution_type,
        "rank_a": rank_a,
        "rank_augmented": rank_aug,
        "variables": [str(u) for u in unknowns],
        "free_parameters": [str(f) for f in free_syms],
        "solution": [str(v) for v in sol_tuple],
        "solution_latex": s.latex(sol_vec),
        "verified_substitution": bool(verified),
        "exact": True,
        "status": "computed",
        "evidence_type": "symbolic_math",
        "method": "bounded_sympy_linsolve",
        "assumptions": f"精确有理/符号求解（≤ {MAX_MATRIX_DIM} 维），已执行 A·x − b = 0 代回验算（verified={verified}）。",
    }


def _prepare_ode_expr(text: str, func_name: str, var_name: str) -> str:
    """Rewrite standard ODE shorthand (y'', y', dy/dx, d^2y/dx^2) into safe AST calls."""
    out = text.strip()
    out = re.sub(rf"d\^2\s*{func_name}\s*/\s*d{var_name}\^2", f"__DTWO({func_name}({var_name}))", out)
    out = re.sub(rf"d2\s*{func_name}\s*/\s*d{var_name}2", f"__DTWO({func_name}({var_name}))", out)
    out = re.sub(rf"d{func_name}\s*/\s*d{var_name}", f"__DONE({func_name}({var_name}))", out)
    out = out.replace(f"{func_name}''", f"__DTWO({func_name}({var_name}))")
    out = out.replace(f"{func_name}'", f"__DONE({func_name}({var_name}))")
    # Replace bare function symbol y (not already y(x) and not part of a longer identifier) with y(x)
    out = re.sub(rf"\b{func_name}\b(?!\s*\()", f"{func_name}({var_name})", out)
    return out


def solve_ode(equation: str, func_name: str = "y", variable: str = "x") -> dict:
    """Solve 1st/2nd-order ODE via SymPy dsolve with mandatory checkodesol back-verification."""
    var_name = _validate_variable(variable)
    fn = str(func_name or "y").strip()
    if fn not in {"y", "u", "z"} or fn == var_name:
        raise ExactMathError("未知函数名仅支持 y、u、z 且不能与自变量相同。")
    raw = str(equation or "").strip().replace("＝", "=")
    if raw.count("=") > 1:
        raise ExactMathError("微分方程最多只能包含一个等号 '='。")
    if "=" in raw:
        lhs_raw, rhs_raw = raw.split("=", 1)
    else:
        lhs_raw, rhs_raw = raw, "0"

    x_sym = s.Symbol(var_name)
    y_func = s.Function(fn)
    extra_calls = {
        fn: lambda arg: y_func(arg),
        "__DONE": lambda expr: s.Derivative(expr, x_sym, 1),
        "__DTWO": lambda expr: s.Derivative(expr, x_sym, 2),
    }

    _, lhs_expr = parse_symbolic_expr(_prepare_ode_expr(lhs_raw, fn, var_name), variables={var_name: x_sym}, extra_calls=extra_calls)
    _, rhs_expr = parse_symbolic_expr(_prepare_ode_expr(rhs_raw, fn, var_name), variables={var_name: x_sym}, extra_calls=extra_calls)
    ode_eq = s.Eq(lhs_expr, rhs_expr)
    if not ode_eq.has(s.Derivative):
        raise ExactMathError("未检测到导数项（请使用 y'、y'' 或 dy/dx 表示导数）。")

    try:
        sols = s.dsolve(ode_eq, y_func(x_sym))
    except Exception as exc:
        raise ExactMathError(f"受控 ODE 求解器未能求得封闭通解：{type(exc).__name__}") from exc

    sol_list = sols if isinstance(sols, list) else [sols]
    sol_list = sol_list[:4]
    verified_all = True
    for sol in sol_list:
        try:
            ok, _ = s.checkodesol(ode_eq, sol)
            if ok is not True:
                verified_all = False
        except Exception:
            verified_all = False

    return {
        **_provenance("solve_ode", {"equation": equation, "func_name": fn, "variable": var_name}),
        "equation": raw,
        "equation_latex": s.latex(ode_eq),
        "func_name": fn,
        "variable": var_name,
        "solutions": [str(sol) for sol in sol_list],
        "solutions_latex": [s.latex(sol) for sol in sol_list],
        "verified_by_substitution": bool(verified_all),
        "exact": True,
        "status": "computed",
        "evidence_type": "symbolic_math",
        "method": "bounded_sympy_dsolve",
        "assumptions": f"求解 1–2 阶常微分方程封闭通解（C1、C2 为任意常数），已执行 checkodesol 回代验算（verified={verified_all}）；奇解与定义域边界需另行核查。",
    }


def solve_equation(equation: str, variable: str = "x") -> dict:
    """Solve a bounded single-variable equation with mandatory root back-substitution."""
    var_name = _validate_variable(variable)
    raw = str(equation or "").strip().replace("＝", "=")
    if not raw:
        raise ExactMathError("方程不能为空。")
    if raw.count("=") > 1:
        raise ExactMathError("方程最多只能包含一个等号 '='。")
    lhs_raw, rhs_raw = raw.split("=", 1) if "=" in raw else (raw, "0")
    sym = s.Symbol(var_name)
    _, lhs_expr = parse_symbolic_expr(lhs_raw, variables={var_name: sym})
    _, rhs_expr = parse_symbolic_expr(rhs_raw, variables={var_name: sym})
    eq = s.Eq(lhs_expr, rhs_expr)
    diff_expr = lhs_expr - rhs_expr
    try:
        roots = s.solve(eq, sym)
    except Exception as exc:
        raise ExactMathError(f"受控方程求解器无法给出封闭解：{type(exc).__name__}") from exc
    roots = list(roots)[:12]
    verified_flags = []
    for r in roots:
        try:
            verified_flags.append(bool(s.simplify(diff_expr.subs(sym, r)) == 0))
        except Exception:
            verified_flags.append(False)

    return {
        **_provenance("solve_equation", {"equation": equation, "variable": var_name}),
        "equation": raw,
        "equation_latex": s.latex(eq),
        "variable": var_name,
        "solutions": [str(r) for r in roots],
        "solutions_latex": [s.latex(r) for r in roots],
        "all_roots_verified": bool(roots and all(verified_flags)) if roots else True,
        "exact": True,
        "status": "computed",
        "evidence_type": "symbolic_math",
        "method": "bounded_sympy_solve",
        "assumptions": f"在复数域求封闭解（最多展示 12 个解），已逐根代回原方程核验（all_verified={all(verified_flags) if roots else True}）；未验证增根与定义域约束。",
    }


def _classify_symmetric_definiteness(hessian: s.Matrix, variables: list[s.Symbol]) -> tuple[str, list[str], bool]:
    """Classify a symmetric constant (or evaluated) matrix using leading principal minors / eigenvalues."""
    n = hessian.rows
    leading = [s.simplify(hessian[:k, :k].det()) for k in range(1, n + 1)]
    leading_str = [str(v) for v in leading]
    if any(v.has(*variables) for v in leading):
        return "point_dependent", leading_str, False
    try:
        numeric_vals = [float(s.N(v)) for v in leading]
    except (TypeError, ValueError):
        return "indeterminate", leading_str, False
    if all(v > 0 for v in numeric_vals):
        return "positive_definite", leading_str, True
    if all(((-1) ** (i + 1)) * v > 0 for i, v in enumerate(numeric_vals)):
        return "negative_definite", leading_str, True
    try:
        eigs = [complex(s.N(ev, 12)) for ev in hessian.eigenvals().keys()]
        if all(abs(e.imag) < 1e-10 for e in eigs):
            reals = [e.real for e in eigs]
            if all(r >= -1e-10 for r in reals) and any(r > 1e-10 for r in reals):
                return "positive_semidefinite", leading_str, True
            if all(r <= 1e-10 for r in reals) and any(r < -1e-10 for r in reals):
                return "negative_semidefinite", leading_str, True
            if any(r > 1e-10 for r in reals) and any(r < -1e-10 for r in reals):
                return "indefinite", leading_str, True
            if all(abs(r) <= 1e-10 for r in reals):
                return "zero_matrix", leading_str, True
    except Exception:
        pass
    return "indeterminate", leading_str, False


def _parse_var_list(variables: list[str] | None, expr_text: str) -> list[str]:
    if variables:
        cleaned = [str(v).strip() for v in variables if str(v).strip()]
    else:
        found = re.findall(r"\b([xytuz])\b", str(expr_text or ""))
        cleaned = list(dict.fromkeys(found)) or ["x", "y"]
    if not 1 <= len(cleaned) <= 4:
        raise ExactMathError("多元分析仅支持 1 到 4 个变量。")
    for v in cleaned:
        _validate_variable(v)
    return cleaned


def symbolic_multivariate_analysis(
    expression: str,
    variables: list[str] | None = None,
    point: dict[str, Any] | None = None,
) -> dict:
    """Compute exact gradient, Hessian, bounded stationary points, and definiteness/convexity classification."""
    var_names = _parse_var_list(variables, expression)
    symbols = [s.Symbol(name, real=True) for name in var_names]
    var_map = dict(zip(var_names, symbols))
    raw, expr = parse_symbolic_expr(expression, variables=var_map)

    grad = [s.simplify(s.diff(expr, sym)) for sym in symbols]
    hessian = s.Matrix([[s.simplify(s.diff(g, sym)) for sym in symbols] for g in grad])

    eval_subs: dict[s.Symbol, s.Expr] = {}
    point_out: dict[str, str] | None = None
    if point:
        point_out = {}
        for name, sym in var_map.items():
            if name not in point:
                raise ExactMathError(f"观察点缺少变量 {name} 的坐标。")
            _, pval = parse_symbolic_expr(str(point[name]), variables={})
            eval_subs[sym] = pval
            point_out[name] = str(pval)

    hessian_eval = hessian.subs(eval_subs) if eval_subs else hessian
    grad_eval = [s.simplify(g.subs(eval_subs)) for g in grad] if eval_subs else grad
    definiteness, leading_minors, is_constant_or_eval = _classify_symmetric_definiteness(hessian_eval, symbols)

    stationary_points: list[dict[str, str]] = []
    try:
        sols = s.solve(grad, symbols, dict=True)
        for sol in sols[:6]:
            if all(s.im(s.simplify(val)) == 0 for val in sol.values()):
                stationary_points.append({sym.name: str(s.simplify(sol[sym])) for sym in symbols if sym in sol})
    except Exception:
        stationary_points = []

    return {
        **_provenance("multivariate_analysis", {"expression": expression, "variables": var_names, "point": point}),
        "expression": raw,
        "expression_latex": s.latex(expr),
        "variables": var_names,
        "point": point_out,
        "gradient": [str(g) for g in grad_eval],
        "gradient_latex": s.latex(s.Matrix(grad_eval)),
        "hessian": [[str(hessian_eval[r, c]) for c in range(len(symbols))] for r in range(len(symbols))],
        "hessian_latex": s.latex(hessian_eval),
        "leading_principal_minors": leading_minors,
        "definiteness": definiteness,
        "global_convex": definiteness in {"positive_definite", "positive_semidefinite"} if (not eval_subs and is_constant_or_eval) else None,
        "stationary_points": stationary_points,
        "exact": True,
        "status": "computed",
        "evidence_type": "symbolic_math",
        "method": "bounded_sympy_multivariate",
        "assumptions": "在实变量上计算精确梯度与 Hessian；全局凸性仅在 Hessian 为常矩阵且半正定/正定时判定，变 Hessian 需指定点或结合定义域验证。",
    }


def symbolic_lagrange_kkt(
    expression: str,
    constraints: list[str],
    variables: list[str] | None = None,
) -> dict:
    """Construct Lagrangian L = f - sum(lambda_i * g_i), solve stationary points, and back-substitute."""
    if not constraints or not 1 <= len(constraints) <= 2:
        raise ExactMathError("拉格朗日乘子法仅支持 1 到 2 个等式约束。")
    combined = " ".join([expression, *constraints])
    var_names = _parse_var_list(variables, combined)
    symbols = [s.Symbol(name, real=True) for name in var_names]
    var_map = dict(zip(var_names, symbols))
    raw_obj, obj = parse_symbolic_expr(expression, variables=var_map)

    parsed_constraints: list[s.Expr] = []
    constraints_latex: list[str] = []
    for raw_c in constraints:
        c_text = str(raw_c or "").strip()
        if "=" in c_text:
            left_s, right_s = c_text.split("=", 1)
            _, left_e = parse_symbolic_expr(left_s, variables=var_map)
            _, right_e = parse_symbolic_expr(right_s, variables=var_map)
            g_expr = s.simplify(left_e - right_e)
        else:
            _, g_expr = parse_symbolic_expr(c_text, variables=var_map)
        parsed_constraints.append(g_expr)
        constraints_latex.append(f"{s.latex(g_expr)} = 0")

    lambdas = [s.Symbol(f"lambda_{i + 1}", real=True) for i in range(len(parsed_constraints))]
    lagrangian = obj - sum(lam * g for lam, g in zip(lambdas, parsed_constraints))
    all_vars = [*symbols, *lambdas]
    eqs = [s.diff(lagrangian, v) for v in all_vars]

    solutions_out: list[dict[str, Any]] = []
    all_verified = True
    try:
        raw_sols = s.solve(eqs, all_vars, dict=True)
    except Exception as exc:
        raise ExactMathError(f"未能求得封闭解：{exc}") from exc

    for sol in raw_sols[:8]:
        vals = {v: s.simplify(sol[v]) for v in all_vars if v in sol}
        grad_ok = all(s.simplify(eq.subs(vals)) == 0 for eq in eqs)
        all_verified = all_verified and grad_ok
        solutions_out.append({
            "point": {sym.name: str(vals[sym]) for sym in symbols if sym in vals},
            "multipliers": {lam.name: str(vals[lam]) for lam in lambdas if lam in vals},
            "objective_value": str(s.simplify(obj.subs(vals))),
            "objective_latex": s.latex(s.simplify(obj.subs(vals))),
            "verified_kkt_stationarity": grad_ok,
        })

    return {
        **_provenance("lagrange_kkt", {"expression": expression, "constraints": constraints, "variables": var_names}),
        "expression": raw_obj,
        "expression_latex": s.latex(obj),
        "constraints_latex": constraints_latex,
        "lagrangian_latex": s.latex(lagrangian),
        "variables": var_names,
        "solutions": solutions_out,
        "all_verified": bool(solutions_out and all_verified) if solutions_out else False,
        "exact": True,
        "status": "computed",
        "evidence_type": "symbolic_math",
        "method": "bounded_sympy_lagrange_kkt",
        "assumptions": "仅检查等式约束的拉格朗日一阶驻点条件 ∇L = 0 并回代验证；未自动判定LICQ正则性、全局最优性与二阶边界条件。",
    }


def symbolic_check_equivalence(
    left: str,
    right: str,
    variable: str = "x",
    variables: list[str] | None = None,
) -> dict:
    """Check whether two symbolic expressions are algebraically equivalent; find a rational witness if not."""
    if variables:
        var_names = _parse_var_list(variables, f"{left} {right}")
    else:
        _validate_variable(variable)
        var_names = [variable]
    symbols = [s.Symbol(name, real=True) for name in var_names]
    var_map = dict(zip(var_names, symbols))
    raw_l, expr_l = parse_symbolic_expr(left, variables=var_map)
    raw_r, expr_r = parse_symbolic_expr(right, variables=var_map)
    diff = expr_l - expr_r

    simplified = s.simplify(diff)
    if simplified != 0:
        try:
            if s.expand(diff) == 0:
                simplified = s.Integer(0)
            elif s.trigsimp(diff) == 0:
                simplified = s.Integer(0)
        except Exception:
            pass

    equivalent = simplified == 0
    witness = None
    if not equivalent:
        probes = [s.Integer(0), s.Integer(1), s.Integer(2), s.Integer(-1), s.Rational(1, 2)]
        for val in probes:
            subs = {sym: val for sym in symbols}
            try:
                lv = s.simplify(expr_l.subs(subs))
                rv = s.simplify(expr_r.subs(subs))
                if lv.is_finite is False or rv.is_finite is False or lv.has(s.zoo, s.nan) or rv.has(s.zoo, s.nan):
                    continue
                if s.simplify(lv - rv) != 0:
                    witness = {
                        "point": {sym.name: str(val) for sym in symbols},
                        "left_value": str(lv),
                        "right_value": str(rv),
                    }
                    break
            except Exception:
                continue

    return {
        **_provenance("check_equivalence", {"left": left, "right": right, "variables": var_names}),
        "left": raw_l,
        "right": raw_r,
        "left_latex": s.latex(expr_l),
        "right_latex": s.latex(expr_r),
        "difference": str(simplified),
        "difference_latex": s.latex(simplified),
        "equivalent": equivalent,
        "witness": witness,
        "exact": True,
        "status": "computed" if equivalent else "counterexample_found" if witness else "inconclusive",
        "evidence_type": "symbolic_math",
        "method": "bounded_sympy_equivalence",
        "assumptions": "在实变量上通过 simplify/expand/trigsimp 化简差式；不等时尝试有限有理测试点构造反例见证（未处理分段绝对值与复支割）。",
    }


def dispatch_symbolic_math(operation: str, parameters: dict) -> dict:
    """Unified dispatcher for /ai/tools/symbolic and agent symbolic_math actions."""
    op = str(operation or "").strip().lower()
    if op in {"symbolic_differentiate", "sympy_diff", "higher_derivative"}:
        return symbolic_differentiate(
            str(parameters.get("expression", "")),
            variable=str(parameters.get("variable", "x")),
            order=int(parameters.get("order", 1)),
        )
    if op == "limit":
        return symbolic_limit(
            str(parameters.get("expression", "")),
            variable=str(parameters.get("variable", "x")),
            point=parameters.get("point", "0"),
            direction=str(parameters.get("direction", "+-")),
        )
    if op in {"indefinite_integral", "definite_integral", "symbolic_integrate"}:
        return symbolic_integrate(
            str(parameters.get("expression", "")),
            variable=str(parameters.get("variable", "x")),
            lower=parameters.get("lower"),
            upper=parameters.get("upper"),
        )
    if op in {"series", "taylor", "maclaurin"}:
        return symbolic_series(
            str(parameters.get("expression", "")),
            variable=str(parameters.get("variable", "x")),
            point=parameters.get("point", "0"),
            order=int(parameters.get("order", 5)),
        )
    if op in {"matrix_analysis", "matrix", "eigenvalues", "determinant", "inverse"}:
        if parameters.get("matrix") is None:
            raise ExactMathError("矩阵分析需要提供二维数组 matrix。")
        return symbolic_matrix_analysis(parameters["matrix"])
    if op in {"solve_linear_system", "linear_system"}:
        if parameters.get("matrix_a") is None or parameters.get("vector_b") is None:
            raise ExactMathError("线性方程组求解需要提供 matrix_a 与 vector_b。")
        return solve_linear_system(parameters["matrix_a"], parameters["vector_b"])
    if op in {"solve_ode", "ode"}:
        return solve_ode(
            str(parameters.get("equation", "")),
            func_name=str(parameters.get("func_name", "y")),
            variable=str(parameters.get("variable", "x")),
        )
    if op in {"solve_equation", "equation"}:
        return solve_equation(
            str(parameters.get("equation", "")),
            variable=str(parameters.get("variable", "x")),
        )
    if op in {"multivariate_analysis", "gradient", "hessian", "convexity"}:
        return symbolic_multivariate_analysis(
            str(parameters.get("expression", "")),
            variables=parameters.get("variables"),
            point=parameters.get("point_map") or (parameters.get("point") if isinstance(parameters.get("point"), dict) else None),
        )
    if op in {"lagrange_kkt", "lagrange", "kkt"}:
        constraints = parameters.get("constraints")
        if not constraints:
            raise ExactMathError("拉格朗日乘子法需要提供 constraints 约束列表。")
        return symbolic_lagrange_kkt(
            str(parameters.get("expression", "")),
            list(constraints),
            variables=parameters.get("variables"),
        )
    if op in {"check_equivalence", "equivalence", "step_equivalence"}:
        if not parameters.get("left") or not parameters.get("right"):
            raise ExactMathError("步间等价检验需要提供 left 与 right 两个表达式。")
        return symbolic_check_equivalence(
            str(parameters["left"]),
            str(parameters["right"]),
            variable=str(parameters.get("variable", "x")),
            variables=parameters.get("variables"),
        )
    raise ExactMathError(
        "不支持的符号计算操作；支持 limit、symbolic_differentiate、indefinite_integral、definite_integral、"
        "series、matrix_analysis、solve_linear_system、solve_ode、solve_equation、multivariate_analysis、lagrange_kkt、check_equivalence。"
    )


def format_symbolic_answer(result: dict) -> str:
    """Format a verified bounded_sympy result into clear Chinese math prose with LaTeX."""
    op = result.get("operation")
    if op == "limit":
        dir_label = {"+-": "", "+": "^+", "-": "^-"}.get(result.get("direction", "+-"), "")
        head = f"\\lim_{{{result['variable']} \\to {result['point_latex']}{dir_label}}} \\left({result['expression_latex']}\\right)"
        if result.get("exists"):
            body = f"结论：\\({head} = {result['value_latex']}\\)。"
        else:
            body = f"结论：\\({head}\\) **不存在**。"
            if result.get("left_limit_latex") and result.get("right_limit_latex"):
                body += f"\n依据：左极限为 \\({result['left_limit_latex']}\\)，右极限为 \\({result['right_limit_latex']}\\)，二者不相等。"
        return f"{body}\n适用范围：{result['assumptions']}"

    if op == "symbolic_differentiate":
        order = result.get("order", 1)
        order_label = f"{order} 阶导数" if order > 1 else "导函数"
        return (
            f"结论：对 \\({result['expression_latex']}\\) 求 {order_label}，得 \\({result['derivative_latex']}\\)。\n"
            f"依据：由受控 SymPy 符号微分引擎精确求导。\n"
            f"适用范围：{result['assumptions']}"
        )

    if op == "indefinite_integral":
        check_tag = "已通过求导回代核验 \\(F'(x)=f(x)\\)" if result.get("verified_by_differentiation") else "待进一步核验"
        return (
            f"结论：\\(\\int \\left({result['expression_latex']}\\right)\\,d{result['variable']} = {result['antiderivative_latex']} + C\\)。\n"
            f"依据：受控 SymPy 符号积分并执行微分反验（{check_tag}）。\n"
            f"适用范围：{result['assumptions']}"
        )

    if op == "definite_integral":
        antideriv = f"\n原函数：\\({result['antiderivative_latex']}\\)。" if result.get("antiderivative_latex") else ""
        return (
            f"结论：\\(\\int_{{{result['lower_latex']}}}^{{{result['upper_latex']}}} \\left({result['expression_latex']}\\right)\\,d{result['variable']} = {result['value_latex']}\\)。"
            f"{antideriv}\n"
            f"依据：由受控 SymPy 符号积分引擎精确计算。\n"
            f"适用范围：{result['assumptions']}"
        )

    if op == "series":
        return (
            f"结论：\\({result['expression_latex']}\\) 在 \\({result['variable']} = {result['point_latex']}\\) 处的 {result['order']} 阶展开为：\n"
            f"\\[{result['series_latex']}\\]\n"
            f"依据：由受控 SymPy 符号泰勒展开精确计算。\n"
            f"适用范围：{result['assumptions']}"
        )

    if op == "matrix_analysis":
        lines = [
            f"结论：矩阵 \\(A = {result['matrix_latex']}\\)（{result['shape'][0]}×{result['shape'][1]}）的精确分析结果：",
            f"- 秩：\\(\\operatorname{{rank}}(A) = {result['rank']}\\)，零度：\\({result['nullity']}\\)",
            f"- 最简行阶梯形：\\(\\operatorname{{rref}}(A) = {result['rref_latex']}\\)",
        ]
        if result.get("square"):
            lines.append(f"- 行列式：\\(\\det(A) = {result['determinant_latex']}\\)，迹：\\(\\operatorname{{tr}}(A) = {result['trace_latex']}\\)")
            lines.append(f"- 特征多项式：\\(p(\\lambda) = {result['charpoly_latex']}\\)")
            if result.get("eigenvalues"):
                eig_str = "，".join(f"\\({e['latex']}\\)（重数 {e['multiplicity']}）" for e in result["eigenvalues"])
                lines.append(f"- 精确特征值：{eig_str}")
            if result.get("invertible") and result.get("inverse_latex"):
                lines.append(f"- 逆矩阵：\\(A^{{-1}} = {result['inverse_latex']}\\)")
            else:
                lines.append("- 可逆性：不可逆（\\(\\det(A)=0\\)）")
            checks = result.get("checks") or {}
            passed = [k for k, v in checks.items() if v]
            lines.append(f"依据：SymPy 精确有理线性代数计算（通过自检：{', '.join(passed) or '基础秩检'}）。")
        lines.append(f"适用范围：{result['assumptions']}")
        return "\n".join(lines)

    if op == "solve_linear_system":
        sol_type = result.get("solution_type")
        if sol_type == "inconsistent":
            body = f"结论：线性方程组**无解**（\\(\\operatorname{{rank}}(A) = {result['rank_a']} < \\operatorname{{rank}}([A|b]) = {result['rank_augmented']}\\)）。"
        elif sol_type == "unique":
            body = f"结论：线性方程组有**唯一精确解** \\(x = {result['solution_latex']}\\)。"
        else:
            free = "、".join(result.get("free_parameters") or [])
            body = f"结论：线性方程组有**无穷多解**（自由参数：{free}），通解为 \\(x = {result['solution_latex']}\\)。"
        check_tag = "已通过 A·x = b 回代核验" if result.get("verified_substitution") else "请复核"
        return f"{body}\n依据：受控 SymPy 精确线性求解（{check_tag}）。\n适用范围：{result['assumptions']}"

    if op == "solve_ode":
        sols = "\n".join(f"\\[{latex}\\]" for latex in result.get("solutions_latex") or [])
        check_tag = "已通过 checkodesol 回代原方程验算" if result.get("verified_by_substitution") else "请手动核验通解与定义域"
        return (
            f"结论：微分方程 \\({result['equation_latex']}\\) 的通解为：\n{sols}\n"
            f"依据：受控 SymPy `dsolve` 求解（{check_tag}）。\n"
            f"适用范围：{result['assumptions']}"
        )

    if op == "solve_equation":
        if result.get("solutions_latex"):
            roots = "，".join(f"\\({r}\\)" for r in result["solutions_latex"])
            body = f"结论：方程 \\({result['equation_latex']}\\) 关于 \\({result['variable']}\\) 的精确解为：{roots}。"
        else:
            body = f"结论：方程 \\({result['equation_latex']}\\) 未求得封闭解。"
        check_tag = "全部解已代回原方程核验通过" if result.get("all_roots_verified") else "部分解请手动核验"
        return f"{body}\n依据：受控 SymPy 符号求解（{check_tag}）。\n适用范围：{result['assumptions']}"

    if op == "multivariate_analysis":
        def_map = {
            "positive_definite": "正定（严格局部极小/严格凸）",
            "positive_semidefinite": "半正定（凸）",
            "negative_definite": "负定（严格局部极大/严格凹）",
            "negative_semidefinite": "半负定（凹）",
            "indefinite": "不定（鞍点）",
            "point_dependent": "随坐标点变化",
        }
        def_label = def_map.get(result.get("definiteness"), result.get("definiteness"))
        pts = "、".join(str(p) for p in result.get("stationary_points") or []) or "未求得实驻点或非封闭"
        return (
            f"结论：函数 \\(f = {result['expression_latex']}\\) 的精确多元分析：\n"
            f"- 梯度：\\(\\nabla f = {result['gradient_latex']}\\)\n"
            f"- Hessian：\\(H_f = {result['hessian_latex']}\\)\n"
            f"- 顺序主子式：{', '.join(result.get('leading_principal_minors') or [])}\n"
            f"- 判定：{def_label}；驻点：{pts}\n"
            f"适用范围：{result['assumptions']}"
        )

    if op == "lagrange_kkt":
        sol_lines = [
            f"- 点 {item['point']}，乘子 {item['multipliers']}，目标值 \\({item['objective_latex']}\\)（驻点回代：{'通过' if item['verified_kkt_stationarity'] else '未通过'}）"
            for item in result.get("solutions") or []
        ] or ["- 未求得封闭驻点。"]
        return (
            f"结论：拉格朗日函数 \\(L = {result['lagrangian_latex']}\\) 的一阶驻点：\n"
            + "\n".join(sol_lines)
            + f"\n适用范围：{result['assumptions']}"
        )

    if op == "check_equivalence":
        if result.get("equivalent"):
            body = f"结论：\\({result['left_latex']} \\equiv {result['right_latex']}\\) **代数等价**（差式化简为 0）。"
        elif result.get("witness"):
            w = result["witness"]
            body = f"结论：两式**不等价**，反例见证点 {w['point']}（左 = {w['left_value']}，右 = {w['right_value']}）。"
        else:
            body = f"结论：暂未能化简差式 \\({result['difference_latex']}\\) 为 0，需进一步核验。"
        return f"{body}\n适用范围：{result['assumptions']}"

    return f"结论：受控 SymPy 符号计算已完成。\n适用范围：{result.get('assumptions', '')}"


# ---------------------------------------------------------------------------
# Warm multiprocessing worker with hard wall-clock timeout & bounded LRU cache
# ---------------------------------------------------------------------------

_SYMBOLIC_CACHE: OrderedDict = OrderedDict()
_SYMBOLIC_CACHE_MAX = 256
_SYMBOLIC_CACHE_LOCK = threading.Lock()
_SYMBOLIC_WORKER_LOCK = threading.Lock()
_SYMBOLIC_WORKER_PROC = None
_SYMBOLIC_WORKER_REQ = None
_SYMBOLIC_WORKER_RES = None


def _symbolic_worker_loop(req_q, res_q):
    while True:
        item = req_q.get()
        if item is None:
            break
        operation, parameters = item
        try:
            res_q.put({"result": dispatch_symbolic_math(operation, parameters)})
        except ExactMathError as exc:
            res_q.put({"exact_error": str(exc)})
        except Exception as exc:
            res_q.put({"error": str(exc) or "符号计算执行失败"})


def _shutdown_symbolic_worker():
    global _SYMBOLIC_WORKER_PROC, _SYMBOLIC_WORKER_REQ, _SYMBOLIC_WORKER_RES
    proc, req_q, res_q = _SYMBOLIC_WORKER_PROC, _SYMBOLIC_WORKER_REQ, _SYMBOLIC_WORKER_RES
    _SYMBOLIC_WORKER_PROC = _SYMBOLIC_WORKER_REQ = _SYMBOLIC_WORKER_RES = None
    if proc is not None:
        try:
            if proc.is_alive():
                if req_q is not None:
                    try:
                        req_q.put_nowait(None)
                    except Exception:
                        pass
                proc.join(timeout=0.35)
                if proc.is_alive():
                    proc.terminate()
                    proc.join(timeout=1.0)
        except Exception:
            pass
    for q in (req_q, res_q):
        if q is not None:
            try:
                q.close()
                q.cancel_join_thread()
            except Exception:
                pass


atexit.register(_shutdown_symbolic_worker)


def _ensure_symbolic_worker():
    global _SYMBOLIC_WORKER_PROC, _SYMBOLIC_WORKER_REQ, _SYMBOLIC_WORKER_RES
    if _SYMBOLIC_WORKER_PROC is not None and _SYMBOLIC_WORKER_PROC.is_alive():
        return _SYMBOLIC_WORKER_REQ, _SYMBOLIC_WORKER_RES
    _shutdown_symbolic_worker()
    ctx = mp.get_context("spawn")
    req_q = ctx.Queue()
    res_q = ctx.Queue()
    proc = ctx.Process(target=_symbolic_worker_loop, args=(req_q, res_q), daemon=True)
    proc.start()
    _SYMBOLIC_WORKER_PROC, _SYMBOLIC_WORKER_REQ, _SYMBOLIC_WORKER_RES = proc, req_q, res_q
    return req_q, res_q


def execute_symbolic_math_safe(
    operation: str,
    parameters: dict,
    timeout_seconds: float | None = None,
) -> dict:
    """Execute dispatch_symbolic_math inside an isolated warm worker with hard timeout."""
    raw_timeout = timeout_seconds
    if raw_timeout is None:
        try:
            raw_timeout = float(os.getenv("MATH_AGENT_SYMPY_TIMEOUT_SECONDS", "8.0"))
        except (TypeError, ValueError):
            raw_timeout = 8.0
    timeout = max(1.0, min(30.0, float(raw_timeout)))

    if os.getenv("MATH_AGENT_SYMPY_INPROCESS") == "1":
        return dispatch_symbolic_math(operation, parameters)

    cache_key = (str(operation or "").strip().lower(), json.dumps(parameters, sort_keys=True, ensure_ascii=False))
    with _SYMBOLIC_CACHE_LOCK:
        cached = _SYMBOLIC_CACHE.get(cache_key)
        if cached is not None:
            _SYMBOLIC_CACHE.move_to_end(cache_key)
            return copy.deepcopy(cached)

    with _SYMBOLIC_WORKER_LOCK:
        try:
            req_q, res_q = _ensure_symbolic_worker()
            req_q.put((operation, parameters))
            value = res_q.get(timeout=timeout)
        except Empty as exc:
            _shutdown_symbolic_worker()
            raise SymbolicTimeoutError(f"符号计算超过 {timeout:g} 秒，请简化表达式或矩阵。") from exc
        except SymbolicTimeoutError:
            raise
        except Exception as exc:
            _shutdown_symbolic_worker()
            raise ExactMathError(f"符号计算子进程异常：{exc}") from exc

    if "exact_error" in value:
        raise ExactMathError(value["exact_error"])
    if "error" in value:
        raise ExactMathError(value["error"])

    result = value["result"]
    with _SYMBOLIC_CACHE_LOCK:
        _SYMBOLIC_CACHE[cache_key] = copy.deepcopy(result)
        _SYMBOLIC_CACHE.move_to_end(cache_key)
        while len(_SYMBOLIC_CACHE) > _SYMBOLIC_CACHE_MAX:
            _SYMBOLIC_CACHE.popitem(last=False)
    return result
