"""L4 Socratic 3-level Lean 4 tutor hints (spoiler-guarded) and failure analytics."""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

FAILURE_LABELS_ZH: dict[str, tuple[str, str]] = {
    "arithmetic_counterexample": ("前提缺失 / 存在算术或实数反例", "建议优先练习不等式边界检查与显式写清非负/非零前提。"),
    "real_counterexample": ("实数数值反例", "建议先代入边界点（0、1、1/2、负数）检验中间断言是否恒成立。"),
    "unsolved_goal": ("证明目标未闭合", "建议用 `have step_k` 把大目标拆成 2–3 个小引理逐步闭合。"),
    "type_mismatch": ("命题/类型不匹配", "建议核对引理结论与当前 `⊢` 目标的量词顺序及 Nat/Int/ℝ 类型转换。"),
    "unknown_symbol": ("引理或策略名称不熟", "建议善用内置 Mathlib 4.19 检索栏查找精确名称并点击 `＋import`。"),
    "missing_mathlib_tactic": ("未导入对应 Mathlib 策略模块", "使用 `linarith`/`ring`/`positivity` 前请确认已导入对应 `Mathlib.Tactic.*`。"),
    "typeclass_missing": ("类型类实例缺失", "建议显式标注变量类型（如 `(x : ℝ)`）并检查空间结构假设。"),
    "shortcut_detected": ("自然语言论证跳步", "建议把每步关键变形显式写出依据，避免跳过核心放缩或构造步骤。"),
    "compile_error": ("Lean 语法或缩进错误", "建议先生成分步骨架，在骨架内逐步替换子证明。"),
}

_TACTIC_TOKENS = ("intro", "have", "exact", "apply", "rw", "simp", "omega", "linarith", "nlinarith", "ring", "positivity", "rcases", "induction", "constructor", "by_contra")
_TRY_THIS_RE = re.compile(r"Try this:\s*(.+)")


def _describe_goal_structure_zh(target: str, hypotheses: list[dict[str, str]]) -> tuple[str, str]:
    """Level 1 pure mathematical reasoning prompt without naming any Lean tactics."""
    t = (target or "").strip()
    has_ex_hyp = any("∃" in str(h.get("type") or "") for h in hypotheses)
    has_and_hyp = any("∧" in str(h.get("type") or "") for h in hypotheses)
    if t.startswith("∀") or "→" in t:
        q = "目标是一个“若…则…”或全称命题：先把任意变量与前提假设引入上下文，明确已知什么、要证什么。"
        sub = "引入前提后，观察已知条件里是否有存在量词或合取条件可以进一步拆开？"
    elif "↔" in t:
        q = "目标是一个“当且仅当”双向等价命题：需要拆成正向（⇒）与反向（⇐）两个独立子证明分别完成。"
        sub = "先看哪个方向可以直接由定义展开，另一个方向是否需要反证法？"
    elif "∃" in t:
        q = "目标是存在性命题（∃）：关键是利用已知条件显式构造出那个“见证对象”，再验证它满足后面的性质。"
        sub = "如果前提里也有“存在某个 k/t”，是否应该先把前提中的见证元素取出来，再用它拼出目标所需的对象？" if has_ex_hyp else "观察目标中的等式或不等式关系，能否从已知量直接写出候选对象？"
    elif "∧" in t:
        q = "目标是合取命题（同时证明两部分）：把它拆成两个独立的子结论逐一击破。"
        sub = "哪一半结论更简单或能给另一半提供中间过渡？"
    elif any(k in t for k in ("IsCompact", "IsOpen", "IsClosed", "IsConnected", "Continuous", "Tendsto", "CauchySeq", "MeasurableSet", "AEMeasurable", "Convex")):
        q = "目标属于分析/拓扑/测度结构性质：核对当前已知映射或集合满足的定义条件与定理前提是否完全对齐。"
        sub = "检查前提列表里的函数连续性/可测性假设，哪一条定理能把已知集合/序列性质传递到目标上？"
    elif any(op in t for op in ("≤", "<", "≥", ">")):
        q = "目标是不等式放缩：思考是通过移项作差配成非负项（如平方项），还是由已知不等式线性叠加得到。"
        sub = "检查是否还缺少某个非负中间事实（例如某项平方 ≥ 0 或系数 ≥ 0）作为桥梁？"
    elif "=" in t:
        q = "目标是等式恒等变形：观察左右两侧差异，能否用已知等式代换，或展开化简到同一标准形式？"
        sub = "如果前提中有合取条件，记得先把前提拆成单独的等式再代入。" if has_and_hyp else "哪一个已知等式能率先消除目标中最复杂的项？"
    else:
        q = "先对照上下文中的已知前提与待证目标 `⊢`，找出连接前提与结论的中间过渡命题。"
        sub = "能否先写下一条显而易见的中间结论，把一步大跨度推理拆成两小步？"
    return q, sub


def _probe_library_search(formal_statement: str, proof_body: str, target_line1: int, imports: str) -> str | None:
    """Bounded read-only `exact?` probe via warm Lean LSP to discover exact lemma suggestions."""
    try:
        from app.ai.lean_check import _check_lean_workspace, validate_locked_signature
        from app.ai.lean_lsp import lsp_check_document, lsp_enabled
        if not lsp_enabled():
            return None
        avail, _cmd, cwd, _reason = _check_lean_workspace(imports)
        if not avail:
            return None
        header, _thm = validate_locked_signature(formal_statement, imports=imports)
        imp_lines = [ln.strip() for ln in (imports or "").splitlines() if ln.strip()]
        header_parts = [*imp_lines, *([""] if imp_lines else []), header]
        raw_lines = (proof_body or "").splitlines()
        idx = max(0, min(len(raw_lines), int(target_line1) - 1))
        indent_m = re.match(r"^(\s*)", raw_lines[idx]) if idx < len(raw_lines) else None
        indent = indent_m.group(1) if indent_m else ""
        probe_body = [*raw_lines[:idx], f"{indent}exact?"]
        assembled = "\n".join([*header_parts, *[(f"  {ln}" if ln.strip() else "  ") for ln in probe_body], ""])
        timeout = 14.0 if "Mathlib" in (imports or "") else 4.5
        res = lsp_check_document(assembled, imports, Path(cwd) if cwd else None, timeout_seconds=timeout)
        for diag in res.get("diagnostics") or []:
            m = _TRY_THIS_RE.search(str(diag.get("message") or ""))
            if m:
                suggestion = m.group(1).strip()
                if "sorry" not in suggestion:
                    return suggestion[:240]
    except Exception:
        return None
    return None


def generate_socratic_lean_hint(
    formal_statement: str,
    proof_body: str = "",
    *,
    level: int = 1,
    line: int | None = None,
    imports: str = "",
    theorem_name: str | None = None,
    question: str = "",
) -> dict[str, Any]:
    """Return Level 1 (no-spoiler logic), Level 2 (tactic & lemma cues), or Level 3 (minimal patch)."""
    from app.ai.lean_check import LOCKED_LEAN_TEMPLATES, _extract_top_level_target, _suggest_tactics_for_goal, validate_locked_signature
    from app.ai.lean_lsp import lsp_query_goal

    lvl = max(1, min(3, int(level or 1)))
    locked_header, thm_name = validate_locked_signature(formal_statement, theorem_name=theorem_name, imports=imports)
    raw_lines = (proof_body or "").splitlines()
    query_line = int(line) if line is not None else max(1, len(raw_lines))

    goal_state: dict[str, Any] | None = None
    try:
        g_res = lsp_query_goal(locked_header, proof_body or "", query_line, 0, imports=imports, theorem_name=thm_name, timeout_seconds=15.0)
        goal_state = g_res.get("primary_goal")
    except Exception:
        goal_state = None

    target = str((goal_state or {}).get("target") or _extract_top_level_target(locked_header))
    hyps = list((goal_state or {}).get("hypotheses") or [])
    direction_zh, socratic_question = _describe_goal_structure_zh(target, hyps)

    if lvl == 1:
        return {
            "level": 1,
            "level_label": "L1 · 思路方向（零策略剧透）",
            "theorem_name": thm_name,
            "target": target,
            "goal_state": goal_state,
            "direction_zh": direction_zh,
            "socratic_question": socratic_question,
            "suggested_tactics": [],
            "candidate_lemmas": [],
            "code_patch": None,
            "patch_verified": False,
            "records_hint_level": 1,
            "epistemic_note": "L1 仅提示目标的数学结构拆解方向，不透露具体 Lean 策略与代码。",
        }

    tactics = _suggest_tactics_for_goal(target, imports=imports)
    lemmas: list[dict[str, str]] = []
    try:
        from app.ai.mathlib_index import search_mathlib_lemmas
        found = search_mathlib_lemmas(f"{question} {target}".strip(), limit=4, auto_build=False)
        lemmas = [{"name": it["name"], "module": it["module"], "signature": (it.get("signature") or "")[:120]} for it in (found.get("items") or [])]
    except Exception:
        lemmas = []

    try_this = _probe_library_search(locked_header, proof_body or "", query_line, imports)
    if try_this:
        m_ident = re.search(r"\b(?:exact|apply|refine)\s+([A-Za-z_][A-Za-z0-9_.']*)", try_this)
        if m_ident and not any(x["name"] == m_ident.group(1) for x in lemmas):
            lemmas.insert(0, {"name": m_ident.group(1), "module": "Lean Kernel `exact?` 命中", "signature": "内核库搜索确认可直接用于当前目标"})

    if lvl == 2:
        return {
            "level": 2,
            "level_label": "L2 · 策略与引理线索（不含完整代码）",
            "theorem_name": thm_name,
            "target": target,
            "goal_state": goal_state,
            "direction_zh": direction_zh,
            "socratic_question": "结合下方推荐策略与候选引理签名，尝试自己补齐参数并闭合当前子目标。",
            "suggested_tactics": tactics,
            "candidate_lemmas": lemmas[:5],
            "code_patch": None,
            "patch_verified": False,
            "records_hint_level": 2,
            "epistemic_note": "L2 提供策略名与真实引理线索，保留参数组装由你独立完成。",
        }

    patch_code = try_this
    patch_verified = bool(try_this)
    if not patch_code:
        matched_tmpl = next((t for t in LOCKED_LEAN_TEMPLATES.values() if t["theorem_name"] == thm_name), None)
        if matched_tmpl:
            tmpl_lines = [ln for ln in matched_tmpl["reference_proof_body"].splitlines() if ln.strip()]
            step_idx = min(max(0, query_line - 1), len(tmpl_lines) - 1)
            patch_code = tmpl_lines[step_idx]
            patch_verified = True
        else:
            patch_code = tactics[0] if tactics else "intro h"

    return {
        "level": 3,
        "level_label": "L3 · 当前步最小补丁（记入提示等级）",
        "theorem_name": thm_name,
        "target": target,
        "goal_state": goal_state,
        "direction_zh": direction_zh,
        "socratic_question": "填入此最小补丁后请先观察 Goal State 变化，再继续下一步推导。",
        "suggested_tactics": tactics,
        "candidate_lemmas": lemmas[:5],
        "code_patch": patch_code,
        "patch_verified": patch_verified,
        "records_hint_level": 3,
        "epistemic_note": "使用 L3 最小代码补丁会将作答提示等级记为 ≥ 3，审核通过后记为提示下完成（hinted_complete），不会虚标为独立掌握。",
    }


def aggregate_lean_analytics(db: Session) -> dict[str, Any]:
    """Aggregate historical Lean review failure modes, tactic mastery, and targeted recommendations."""
    from app.models.problem import Problem
    from app.models.problem_attempt import ProblemAttempt

    problems = db.query(Problem).all()
    attempts = db.query(ProblemAttempt).filter(ProblemAttempt.lean_review_json.is_not(None)).order_by(ProblemAttempt.id.asc()).all()
    cat_counts: Counter[str] = Counter()
    tactic_counts: Counter[str] = Counter()
    verified_direct = 0
    draft_verified = 0

    for att in attempts:
        try:
            lr = json.loads(att.lean_review_json or "{}")
        except Exception:
            continue
        st = lr.get("review_status") or lr.get("status")
        if st == "formally_verified":
            verified_direct += 1
            text = str(att.answer or "")
            for tok in _TACTIC_TOKENS:
                if re.search(rf"\b{tok}\b", text):
                    tactic_counts[tok] += 1
        elif st == "formal_draft_verified":
            draft_verified += 1
        if lr.get("shortcut_detected"):
            cat_counts["shortcut_detected"] += 1
        if lr.get("real_counterexamples"):
            cat_counts["real_counterexample"] += 1
        for d in lr.get("diagnoses_zh") or []:
            cat = str((d or {}).get("category") or "")
            if cat:
                cat_counts[cat] += 1

    breakdown = [
        {
            "category": cat,
            "count": cnt,
            "label_zh": FAILURE_LABELS_ZH.get(cat, (cat, "结合 Goal State 分步排查。"))[0],
            "advice_zh": FAILURE_LABELS_ZH.get(cat, (cat, "结合 Goal State 分步排查。"))[1],
        }
        for cat, cnt in cat_counts.most_common()
    ]
    top_weakness = breakdown[0] if breakdown else None
    return {
        "problems_total": len(problems),
        "problems_locked": sum(1 for p in problems if p.formal_status == "locked"),
        "lean_reviewed_attempts": len(attempts),
        "verified_direct_count": verified_direct,
        "draft_verified_count": draft_verified,
        "failure_breakdown": breakdown,
        "top_weakness": top_weakness,
        "tactic_usage": [{"tactic": t, "count": c} for t, c in tactic_counts.most_common(10)],
    }
