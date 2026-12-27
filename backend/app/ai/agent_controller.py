"""Controlled action planning for the mathematical agent.

The planner only selects from an allowlist. It does not execute tools and does
not claim that a mathematical goal is complete.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re


ALLOWED_ACTIONS = {
    "retrieve_knowledge",
    "exact_arithmetic",
    "exact_calculus",
    "symbolic_math",
    "polynomial_identity",
    "counterexample_search",
    "counterexample_catalog",
    "lean_check",
    "lean_review",
    "draft_proof",
    "review_proof",
    "revise_answer",
    "review_revise_review",
    "request_clarification",
    "stop_inconclusive",
}


@dataclass(frozen=True)
class AgentAction:
    name: str
    reason: str
    parameters: dict


_ARITHMETIC_CANDIDATE = re.compile(r"[（(]*[0-9０-９][0-9０-９\s+\-－−—*/×÷%().（）^]*[0-9０-９）)]")
_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")


def extract_arithmetic_expression(text: str) -> str | None:
    """Extract a bounded arithmetic expression from natural-language input.

    This only normalizes syntax. The exact-math evaluator remains the security
    boundary and rejects names, calls, and unsupported AST nodes.
    """
    candidates: list[str] = []
    for match in _ARITHMETIC_CANDIDATE.finditer(text.translate(_FULLWIDTH_DIGITS)):
        candidate = match.group(0).strip().translate(str.maketrans({
            "×": "*", "÷": "/", "－": "-", "−": "-", "—": "-", "（": "(", "）": ")",
        }))
        candidate = re.sub(r"(?<!\*)\^(?!\*)", "**", candidate)
        candidate = re.sub(r"\s+", " ", candidate).strip()
        if any(operator in candidate for operator in ("+", "-", "*", "/", "%")):
            candidates.append(candidate)
    return candidates[-1] if candidates else None


_CALCULUS_BOUND = r"[+-]?\d+(?:\s*/\s*[+-]?\d+)?"


def _parse_calculus_expression(value: str) -> str:
    expression = value.strip().rstrip("。.")
    expression = re.sub(r"^.*?f\(x\)\s*=\s*", "", expression)
    expression = re.sub(r"^(?:函数|表达式)\s*", "", expression)
    return expression.strip()


def extract_calculus_request(question: str, parameters: dict | None = None) -> dict | None:
    """Recognize a deliberately small, explicit polynomial-calculus request."""
    supplied = parameters or {}
    operation = supplied.get("operation")
    expression = supplied.get("expression")
    if operation in {"differentiate", "derivative", "求导"}:
        return {"operation": "differentiate", "expression": expression} if expression else None
    if operation in {"integrate_definite", "definite_integral", "定积分"}:
        return {"operation": "integrate_definite", "expression": expression, "lower": supplied.get("lower"), "upper": supplied.get("upper")}

    text = question.strip().rstrip("。.!?！？；;").strip()
    text = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+", lambda match: "**" + match.group().translate(str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")), text)
    integral = re.search(
        rf"(?:求|计算)?\s*(?:定积分|积分)\s*[:：]?\s*(.+?)\s*[，,;；]?\s*x\s*从\s*({_CALCULUS_BOUND})\s*到\s*({_CALCULUS_BOUND})\s*$",
        text,
    )
    if integral:
        return {"operation": "integrate_definite", "expression": _parse_calculus_expression(integral.group(1)), "lower": integral.group(2), "upper": integral.group(3)}

    incomplete_integral = re.fullmatch(r"(?:求|计算)?\s*定积分\s*[:：]?\s*([^，,;；]+)", text)
    if incomplete_integral:
        return {"operation": "integrate_definite", "expression": _parse_calculus_expression(incomplete_integral.group(1)), "lower": None, "upper": None}

    derivative = re.search(r"(?:求导数|求导|微分)\s*[:：]?\s*(.+)$", text)
    if derivative:
        return {"operation": "differentiate", "expression": _parse_calculus_expression(derivative.group(1))}
    return None


_SYMBOLIC_OPS = {
    "limit",
    "symbolic_differentiate",
    "sympy_diff",
    "higher_derivative",
    "indefinite_integral",
    "definite_integral",
    "symbolic_integrate",
    "series",
    "taylor",
    "maclaurin",
    "matrix_analysis",
    "matrix",
    "eigenvalues",
    "determinant",
    "inverse",
    "solve_linear_system",
    "linear_system",
    "solve_ode",
    "ode",
    "solve_equation",
    "equation",
    "multivariate_analysis",
    "gradient",
    "hessian",
    "convexity",
    "lagrange_kkt",
    "lagrange",
    "kkt",
    "check_equivalence",
    "equivalence",
    "step_equivalence",
}
_CN_ORDER_MAP = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6}


def _extract_json_brackets(text: str) -> list:
    """Safely parse literal JSON nested lists (matrices/vectors) embedded in text."""
    results = []
    idx = 0
    n = len(text)
    while idx < n:
        if text[idx] == "[":
            depth = 0
            for end in range(idx, n):
                if text[end] == "[":
                    depth += 1
                elif text[end] == "]":
                    depth -= 1
                    if depth == 0:
                        candidate = text[idx:end + 1].replace("，", ",").replace("−", "-").replace("－", "-")
                        # Quote rational entries like 1/2 so json.loads can parse cleanly
                        candidate_safe = re.sub(r"(?<=[\[,:\s])([+-]?\d+/\d+)(?=[\],\s])", r'"\1"', candidate)
                        try:
                            parsed = json.loads(candidate_safe)
                            if isinstance(parsed, list):
                                results.append(parsed)
                        except json.JSONDecodeError:
                            pass
                        idx = end
                        break
        idx += 1
    return results


_DERIVATION_CUES = (
    "步骤", "过程", "怎么算", "怎么求", "如何推导", "推导",
    "详细", "分部", "换元", "几何意义", "原理", "讲解", "解释",
)


def wants_step_derivation(question: str) -> bool:
    text = str(question or "")
    return any(cue in text for cue in _DERIVATION_CUES)


def _strip_instruction_tail(text: str) -> str:
    cleaned = re.sub(
        r"(?:[，,;；]\s*(?:并且?|而且|请|要求)?|(?:并且?|而且|请|要求)\s*)(?:写出|给出|说明|解释|展开(?:推导|步骤|过程|说明|讲解)|展示|附带|讲讲|推导).*$",
        "",
        str(text or "").strip(),
    )
    return cleaned.strip().rstrip("，,;；。.")


def extract_symbolic_request(question: str, parameters: dict | None = None) -> dict | None:
    """Recognize bounded SymPy requests (limits, indefinite integrals, series, matrices, linear systems, ODEs, equations)."""
    supplied = parameters or {}
    op = str(supplied.get("operation") or "").strip().lower()
    if op in _SYMBOLIC_OPS:
        return dict(supplied)

    text = question.strip().rstrip("。.!?！？；;").strip()
    if any(word in text for word in ("证明", "为什么", "为何")):
        return None
    core_text = _strip_instruction_tail(text)

    # 1. Limits: 求极限 sin(x)/x，x 趋于 0 / 求右极限 1/x，x -> 0+
    if "极限" in core_text:
        lim_match = re.search(
            r"(?:求|计算)?\s*(左|右)?极限\s*[:：]?\s*(.+?)\s*[，,;；(（]\s*([xtun])\s*(?:趋于|趋近于|->|→)\s*([+-]?(?:oo|inf|∞|pi|π|[0-9./+-]+|[A-Za-z0-9*/+-]+?))([+-])?\s*[)）]?\s*$",
            core_text,
            re.IGNORECASE,
        )
        if lim_match:
            side_cn, expr_raw, var, pt_raw, side_sign = lim_match.groups()
            direction = "-" if (side_cn == "左" or side_sign == "-") else ("+" if (side_cn == "右" or side_sign == "+") else "+-")
            return {
                "operation": "limit",
                "expression": _parse_calculus_expression(expr_raw),
                "variable": var,
                "point": pt_raw.strip(),
                "direction": direction,
            }

    # 2. ODE: 解微分方程 y'' + y = 0 / 求解常微分方程 y' + 2y = 0
    if any(word in core_text for word in ("微分方程", "ODE", "ode")):
        ode_match = re.search(r"(?:求解|解)?\s*(?:常?微分方程|ODE)\s*[:：]?\s*(.+)$", core_text, re.IGNORECASE)
        if ode_match:
            eq = ode_match.group(1).strip()
            if "'" in eq or "dy/dx" in eq or "d^2y/dx^2" in eq or "d2y/dx2" in eq:
                return {"operation": "solve_ode", "equation": eq}

    # 3. Linear system: 解线性方程组 [[2,1],[1,3]] * x = [5,5]
    if "线性方程组" in text:
        literals = _extract_json_brackets(text)
        mat = next((item for item in literals if item and all(isinstance(r, list) for r in item)), None)
        vec = next((item for item in literals if item and not isinstance(item[0], list)), None)
        if mat is not None and vec is not None:
            return {"operation": "solve_linear_system", "matrix_a": mat, "vector_b": vec}

    # 4. Matrix analysis: 求矩阵 [[2,1],[1,2]] 的特征值 / 行列式 / 逆矩阵 / 秩
    if any(word in text for word in ("矩阵", "特征值", "行列式", "逆矩阵", "特征多项式", "行阶梯")):
        literals = _extract_json_brackets(text)
        mat = next((item for item in literals if item and all(isinstance(r, list) for r in item)), None)
        if mat is not None:
            return {"operation": "matrix_analysis", "matrix": mat}

    # 5. Taylor / Maclaurin series: 泰勒展开 sin(x) 到 5 阶 / 麦克劳林展开 exp(x)
    if any(word in core_text for word in ("泰勒展开", "麦克劳林展开", "泰勒级数", "级数展开")):
        ser_match = re.search(
            r"(?:求|计算)?\s*(?:泰勒展开|麦克劳林展开|泰勒级数|级数展开)\s*[:：]?\s*([^，,;；到]+?)(?:\s*[，,;；]?\s*(?:在\s*x\s*=\s*([^\s，,;；到]+))?\s*(?:展开)?(?:到\s*(\d+)\s*阶)?)?$",
            core_text,
        )
        if ser_match:
            expr_raw, pt_raw, order_raw = ser_match.groups()
            order = int(order_raw) if order_raw else 5
            return {
                "operation": "series",
                "expression": _parse_calculus_expression(expr_raw),
                "point": (pt_raw or "0").strip(),
                "order": max(1, min(10, order)),
            }

    # 6. Indefinite integral / antiderivative: 求不定积分 x*exp(x) / 求原函数 sin(x)*cos(x)
    indef_match = re.search(r"(?:求|计算)?\s*(?:不定积分|原函数)\s*[:：]?\s*(.+)$", core_text)
    if indef_match:
        expr_raw = re.sub(r"\s*d[xt]\s*$", "", indef_match.group(1).strip())
        return {"operation": "indefinite_integral", "expression": _parse_calculus_expression(expr_raw)}

    # 7. Higher-order or explicit symbolic derivative: 求二阶导数 sin(x)*exp(x) / 符号求导 sin(x)*exp(x)
    higher_match = re.search(r"(?:求|计算)?\s*([一二三四五六]|[2-6])\s*阶导数?\s*[:：]?\s*(.+)$", core_text)
    if higher_match:
        ord_raw, expr_raw = higher_match.groups()
        order = _CN_ORDER_MAP.get(ord_raw) or int(ord_raw)
        return {"operation": "symbolic_differentiate", "expression": _parse_calculus_expression(expr_raw), "order": order}
    sym_diff_match = re.search(r"(?:SymPy\s*求导|符号求导)\s*[:：]?\s*(.+)$", core_text, re.IGNORECASE)
    if sym_diff_match:
        return {"operation": "symbolic_differentiate", "expression": _parse_calculus_expression(sym_diff_match.group(1)), "order": 1}

    # 8. Equation solving: 解方程 x^3 - 6*x^2 + 11*x - 6 = 0
    eq_match = re.search(r"(?:求解|解)\s*方程\s*[:：]?\s*(.+)$", core_text)
    if eq_match and "微分" not in core_text and "线性方程组" not in core_text:
        eq = eq_match.group(1).strip()
        if "=" in eq or "x" in eq:
            return {"operation": "solve_equation", "equation": eq}

    # 9. Multivariate analysis: 求梯度/海森/Hessian/驻点 x^2 + y^2
    if any(word in core_text for word in ("梯度", "海森", "Hessian", "hessian", "驻点")):
        mv_match = re.search(r"(?:求|计算|分析)?\s*(?:梯度|海森矩阵?|Hessian|hessian|驻点)(?:和|与|及|,|、|\s)*(?:海森矩阵?|Hessian|hessian|驻点|正定性|凸性)*\s*[:：]?\s*([A-Za-z0-9_+\-*/^().\s]+)$", core_text)
        if mv_match:
            expr_raw = _parse_calculus_expression(mv_match.group(1))
            if expr_raw:
                return {"operation": "multivariate_analysis", "expression": expr_raw}

    # 10. Lagrange / KKT: 拉格朗日 x^2 + y^2 约束 x + y = 1
    if any(word in core_text for word in ("拉格朗日", "KKT", "kkt")):
        lag_match = re.search(r"(?:拉格朗日|KKT)\s*[:：]?\s*(.+?)\s*(?:约束|s\.t\.|subject to)\s*[:：]?\s*(.+)$", core_text, re.IGNORECASE)
        if lag_match:
            obj_raw = _parse_calculus_expression(lag_match.group(1))
            constraints = [c.strip() for c in re.split(r"[，,;；]", lag_match.group(2)) if c.strip()]
            if obj_raw and constraints:
                return {"operation": "lagrange_kkt", "expression": obj_raw, "constraints": constraints[:2]}

    # 11. Step equivalence: 检查等价 sin(x)^2 + cos(x)^2 与 1
    equiv_match = re.search(r"(?:检查|验证|判断)?\s*等价\s*[:：]?\s*(.+?)\s*(?:与|和|==|=)\s*(.+)$", core_text)
    if equiv_match:
        left_raw, right_raw = equiv_match.group(1).strip(), equiv_match.group(2).strip()
        if left_raw and right_raw:
            return {"operation": "check_equivalence", "left": left_raw, "right": right_raw}

    return None


def extract_proof_substep_checks(question: str) -> list[dict]:
    """Extract embedded verifiable SymPy sub-steps even when the prompt asks for a proof."""
    text = str(question or "")
    checks: list[dict] = []
    literals = _extract_json_brackets(text)
    mat = next((item for item in literals if item and all(isinstance(r, list) for r in item)), None)
    if mat is not None:
        checks.append({"operation": "matrix_analysis", "matrix": mat})
    # Check gradient/Hessian expressions embedded inside proof prompts
    mv = re.search(r"(?:梯度|Hessian|海森|凸性|鞍点)[^=:：]{0,12}[=:：]?\s*f\([xytuz,\s]+\)\s*=\s*([A-Za-z0-9_+\-*/^().\s]+?)(?:[，,;；。]|$)", text)
    if mv:
        checks.append({"operation": "multivariate_analysis", "expression": mv.group(1).strip()})
    eq = re.search(r"\(([^()]{2,80})\)\s*=\s*([^，,;；。?？]{2,80})", text)
    if eq and any(op in eq.group(1) for op in ("+", "-", "*", "^")) and any(ch in eq.group(1) for ch in "xytuz"):
        checks.append({"operation": "check_equivalence", "left": eq.group(1).strip(), "right": eq.group(2).strip()})
    return checks[:3]


def plan_hybrid_action(
    question: str,
    *,
    evidence: list[dict] | None = None,
    iterations: int = 0,
    parameters: dict | None = None,
    llm_caller=None,
) -> dict:
    """Deterministic-first planner with optional allowlisted LLM override for ambiguous prompts."""
    deterministic = plan_next_action(question, evidence=evidence, iterations=iterations, parameters=parameters)
    if llm_caller is None or deterministic["action"] not in {"retrieve_knowledge", "request_clarification"}:
        return {**deterministic, "planner_source": "deterministic"}
    try:
        raw = llm_caller(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "你是受控数学智能体规划器，只能在白名单动作中选择下一步。"
                        f"允许动作：{sorted(ALLOWED_ACTIONS)}。"
                        '只输出 JSON：{"action":"动作名","reason":"理由","parameters":{}}'
                    ),
                },
                {
                    "role": "user",
                    "content": f"问题：{question}\n已有证据条数：{len(evidence or [])}\n确定性候选：{deterministic['action']}",
                },
            ],
            max_retries=1,
            max_tokens=400,
            timeout=15.0,
            response_format={"type": "json_object"},
        )
        proposal = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(proposal, dict):
            return {**deterministic, "planner_source": "deterministic_fallback"}
        action = str(proposal.get("action") or "")
        params = proposal.get("parameters")
        if action not in ALLOWED_ACTIONS or not isinstance(params, dict):
            return {**deterministic, "planner_source": "deterministic_fallback"}
        return {
            **deterministic,
            "action": action,
            "reason": str(proposal.get("reason") or deterministic["reason"]),
            "parameters": params,
            "planner_source": "hybrid_llm",
        }
    except Exception:
        return {**deterministic, "planner_source": "deterministic_fallback"}


def plan_next_action(
    question: str,
    *,
    evidence: list[dict] | None = None,
    iterations: int = 0,
    parameters: dict | None = None,
) -> dict:
    """Return one bounded next action and explicit stopping rules."""
    text = question.strip()
    evidence = evidence or []
    parameters = parameters or {}
    if not text:
        raise ValueError("问题不能为空。")
    if iterations >= 8:
        action = AgentAction("stop_inconclusive", "已达到单任务最大规划轮数，现有证据不足以继续。", {})
    elif parameters.get("operation") == "polynomial_identity" or "多项式恒等" in text:
        sides = dict(parameters)
        equality = re.fullmatch(r"(?:检查|验证|判断)?\s*多项式恒等式\s*[:：]?\s*([^=]+)=([^=]+)", text)
        if equality:
            sides.setdefault("left", equality.group(1).strip())
            sides.setdefault("right", equality.group(2).strip())
        if sides.get("left") and sides.get("right"):
            action = AgentAction("polynomial_identity", "比较有理数系数多项式的全部系数，不使用有限样本推断恒等。", {"left": sides["left"], "right": sides["right"]})
        else:
            action = AgentAction("request_clarification", "请提供多项式恒等式的左右两侧。", {"missing": [key for key in ("left", "right") if not sides.get(key)]})
    elif (symbolic := extract_symbolic_request(text, parameters)) is not None:
        action = AgentAction("symbolic_math", "题目匹配受控 SymPy 符号计算范围（微积分/矩阵/线性方程组/ODE/方程），调用本地精确符号引擎并执行回代核验。", symbolic)
    elif parameters.get("operation") in {"differentiate", "derivative", "求导", "integrate_definite", "definite_integral", "定积分"} or (any(word in text for word in ("积分", "求导", "导数", "微分")) and not any(word in text for word in ("证明", "为什么"))):
        calculus = extract_calculus_request(text, parameters)
        if calculus and calculus.get("expression") and (calculus["operation"] != "integrate_definite" or all(calculus.get(key) is not None for key in ("lower", "upper"))):
            action = AgentAction("exact_calculus", "题目是受限单变量多项式的符号求导或定积分，调用本地精确微积分工具。", calculus)
        else:
            missing = ["expression"]
            if calculus and calculus.get("operation") == "integrate_definite":
                missing = [key for key in ("expression", "lower", "upper") if calculus.get(key) is None or calculus.get(key) == ""]
            action = AgentAction("request_clarification", "目前本地微积分工具要求给出多项式；定积分还需明确变量 x 的上下限，例如‘求定积分 x^2，x 从 0 到 1’。", {"missing": missing})
    elif any(word in text for word in ("计算", "求值", "等于多少", "分解")):
        expression = parameters.get("expression") or extract_arithmetic_expression(text)
        if expression:
            action = AgentAction("exact_arithmetic", "问题包含明确计算目标，先执行受限精确计算。", {"expression": expression})
        else:
            action = AgentAction("request_clarification", "未能从问题或参数中识别可安全计算的表达式。", {"missing": ["expression"]})
    elif any(word in text for word in ("Lean", "形式化", "可形式化")):
        action = AgentAction("lean_check", "问题明确要求形式化检查，选择已登记的 Lean 模板验证。", {"question": text})
    elif any(word in text for word in ("证明", "推导", "为什么")):
        proof = parameters.get("proof")
        if not proof:
            for item in reversed(evidence):
                result = item.get("result", item)
                if item.get("action") == "draft_proof" and result.get("proof"):
                    proof = result["proof"]
                    break
        has_retrieval = any(item.get("action") == "retrieve_knowledge" for item in evidence)
        has_review = any(item.get("action") in {"review_proof", "review_revise_review"} for item in evidence)
        if has_review:
            action = AgentAction("stop_inconclusive", "证明已完成模型或本地结构审查；当前审查不足以单独构成数学正确性证明。", {})
        elif proof:
            action = AgentAction("review_revise_review", "对已有证明执行审查；发现问题时最多修订一次并再次审查。", {"proof": proof})
        elif has_retrieval:
            retrieved = next((item.get("result", {}) for item in reversed(evidence) if item.get("action") == "retrieve_knowledge"), {})
            action = AgentAction("draft_proof", "已完成知识检索，下一步生成明确标记为待验证的证明草稿。", {
                "question": text,
                "concepts": retrieved.get("concepts", []),
                "sources": retrieved.get("sources", []),
            })
        else:
            action = AgentAction("retrieve_knowledge", "先检索定义、定理和教材依据，再决定证明步骤。", {"query": text})
    elif any(word in text for word in ("是否恒等", "恒等", "反例", "对任意", "所有", "总是", "一定", "是否成立")):
        if parameters.get("left") and parameters.get("right"):
            action = AgentAction("counterexample_search", "比较明确给出的两侧表达式，并在有限整数区间搜索反例。", {"left": parameters["left"], "right": parameters["right"], "range": parameters.get("range", [-10, 10])})
        else:
            action = AgentAction("request_clarification", "有限反例搜索需要明确给出待比较的两个表达式。", {"missing": ["left", "right"]})
    elif not evidence:
        action = AgentAction("retrieve_knowledge", "先查找本地已审核知识和教材片段，明确题目所需定义与条件。", {"query": text})
    else:
        action = AgentAction("request_clarification", "题目缺少可识别的计算或证明目标，需要补充对象、条件或定义域。", {"missing": ["目标", "必要条件或定义域"]})
    if action.name not in ALLOWED_ACTIONS:
        raise RuntimeError("planner produced an action outside the allowlist")
    return {
        "action": action.name,
        "reason": action.reason,
        "parameters": action.parameters,
        "iteration": iterations,
        "allowed_actions": sorted(ALLOWED_ACTIONS),
        "stop_conditions": [
            "发现满足前提的反例时停止并标记 refuted",
            "缺少必要条件时停止并请求澄清",
            "达到 8 轮或总预算时标记 inconclusive",
            "只有满足题型验收条件并附带证据时才能 completed_with_evidence",
        ],
    }
