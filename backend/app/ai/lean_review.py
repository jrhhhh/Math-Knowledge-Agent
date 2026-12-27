"""Locked-signature step-by-step Lean 4 formal review pipeline.

Supports two strict modes:
1. Direct Lean 4 proof body (`input_mode = "lean"`): checked directly against
   the server-locked theorem signature and audited via `#print axioms`.
2. Natural-language proof (`input_mode = "natural_language"`): an LLM splits
   and translates steps into `have step_k` blocks inside the locked signature
   (it cannot alter the theorem header). Even if Lean accepts the formal draft,
   the status is `formal_draft_verified` rather than automatically marking the
   human attempt correct.
"""
from __future__ import annotations

import json
import re
import textwrap
from typing import Any, Literal

from app.ai.lean_check import (
    LOCKED_LEAN_TEMPLATES,
    check_locked_signature_syntax,
    validate_locked_signature,
    verify_locked_lean_proof,
)


_LEAN_CUE_RE = re.compile(
    r"(?:^|\n)\s*(?:intro|intros|have|exact|apply|rw|simp|omega|rcases|cases|induction|refine|constructor|calc|by_contra|contradiction|linarith|nlinarith|ring|positivity|assumption|trivial|decide)\b"
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def detect_proof_input_mode(proof_text: str) -> Literal["lean", "natural_language"]:
    """Heuristically detect whether a submitted proof is Lean 4 tactics or natural language."""
    text = (proof_text or "").strip()
    if not text:
        return "natural_language"
    lean_hits = len(_LEAN_CUE_RE.findall(text))
    cjk_hits = len(_CJK_RE.findall(text))
    if lean_hits >= 2 and cjk_hits <= 6:
        return "lean"
    if lean_hits >= 1 and cjk_hits == 0 and (":=" in text or "⟨" in text or "by" in text):
        return "lean"
    return "natural_language"


def _retrieve_mathlib_context(query: str, limit: int = 6) -> tuple[list[dict[str, Any]], list[str]]:
    try:
        from app.ai.mathlib_index import recommend_mathlib_imports, search_mathlib_lemmas
        res = search_mathlib_lemmas(query, limit=limit, auto_build=False)
        recs = recommend_mathlib_imports(query, max_imports=4)
        return list(res.get("items") or []), recs
    except Exception:
        return [], []


def detect_proof_shortcutting(proof_text: str, assembled_body: str, steps: list[dict[str, Any]]) -> tuple[bool, str | None]:
    """Flag when a multi-step natural-language proof collapses into a single shortcut tactic."""
    nl_lines = [ln.strip() for ln in re.split(r"[\n。；;]+", proof_text or "") if len(ln.strip()) >= 6]
    lean_lines = [ln.strip() for ln in (assembled_body or "").splitlines() if ln.strip() and not ln.strip().startswith("--")]
    has_struct = bool(re.search(r"\b(?:have|calc|induction|cases|rcases)\b", assembled_body or ""))
    heavy = bool(re.search(r"\b(?:nlinarith|linarith|aesop|tauto|simp_all|grind)\b", assembled_body or ""))
    single_exact = len(lean_lines) <= 2 and bool(re.search(r"\bexact\s+[A-Za-z_][A-Za-z0-9_.']*", assembled_body or ""))
    if len(nl_lines) >= 3 and len(lean_lines) <= 2 and not has_struct and (heavy or single_exact):
        return True, f"原证明包含约 {len(nl_lines)} 个论证步骤，但形式化结果压缩为 {len(lean_lines)} 行并直接调用高阶策略或现成引理，可能跳过了你的中间推理过程，请人工重点核对忠实度。"
    return False, None


def _default_llm_caller():
    from app.api.ai import call_deepseek
    return call_deepseek


def _parse_translation_json(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        text = text[start : end + 1]
    data = json.loads(text)
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list):
        raise ValueError("自动形式化返回格式无效：缺少 steps 数组。")
    return data


def _assemble_translated_body(
    translation: dict[str, Any],
    header_line_count: int,
) -> tuple[str, list[dict[str, Any]]]:
    """Assemble LLM-translated Lean step blocks and record exact line-range metadata."""
    body_lines: list[str] = []
    step_metadata: list[dict[str, Any]] = []
    cursor = header_line_count + 1
    for idx, step in enumerate(translation.get("steps") or [], 1):
        if not isinstance(step, dict):
            continue
        label = re.sub(r"[^A-Za-z0-9_]", "_", str(step.get("lean_label") or f"step_{idx}"))
        if not label or label[0].isdigit():
            label = f"step_{idx}"
        code = textwrap.dedent(str(step.get("lean_code") or "")).strip()
        if not code:
            continue
        # Guard against LLM accidentally emitting a nested theorem declaration header.
        code_lines = [
            ln for ln in code.splitlines()
            if ln.strip() and not re.match(r"^\s*theorem\s+[A-Za-z_][A-Za-z0-9_']*\b.*:=\s*by\s*$", ln)
        ]
        if not code_lines:
            continue
        start_line = cursor
        body_lines.extend(code_lines)
        cursor += len(code_lines)
        step_metadata.append({
            "step": int(step.get("step") or idx),
            "lean_label": label,
            "original_text": str(step.get("original_text") or "").strip(),
            "backtranslation_zh": str(step.get("backtranslation_zh") or "").strip(),
            "lean_code": "\n".join(code_lines),
            "line_start": start_line,
            "line_end": cursor - 1,
        })
    final_tactic = str(translation.get("final_tactic") or "").strip()
    if final_tactic:
        final_lines = [ln for ln in final_tactic.splitlines() if ln.strip()]
        start_line = cursor
        body_lines.extend(final_lines)
        cursor += len(final_lines)
        step_metadata.append({
            "step": len(step_metadata) + 1,
            "lean_label": "final_goal",
            "original_text": "闭合最终目标",
            "lean_code": "\n".join(final_lines),
            "line_start": start_line,
            "line_end": cursor - 1,
        })
    return "\n".join(body_lines), step_metadata


def _translate_prompt(
    *,
    question: str,
    formal_statement: str,
    proof_text: str,
    imports: str,
    previous_error: str | None = None,
    previous_body: str | None = None,
    mathlib_lemmas: list[dict[str, Any]] | None = None,
    repair_brief: str | None = None,
) -> list[dict[str, str]]:
    import_note = imports.strip() or "（无外部导入，仅使用 Lean 4.19 核心 Init 库，不要使用 linarith/ring/nlinarith，改用 omega/simp/rw/exact/have）"
    lemma_note = ""
    if mathlib_lemmas:
        lines = [f"- `{it['name']}` ({it['module']}): {it.get('signature', '')[:100]}" for it in mathlib_lemmas[:8]]
        lemma_note = "已从本地 Mathlib 4.19 检索到的真实可用引理（优先使用，切勿编造）：\n" + "\n".join(lines)
    system_msg = (
        "你是严谨的 Lean 4.19 形式化助教。你的任务是把用户的自然语言数学证明忠实地拆解并翻译为 Lean 4 证明体步骤。\n"
        "严格规则：\n"
        "1. 禁止修改、重写或重新声明 theorem 签名；你只输出证明体内部的 steps 与 final_tactic。\n"
        "2. 禁止使用 sorry、admit、axiom、opaque、native_decide、#eval、unsafe、IO 或 System。\n"
        "3. 每步尽量写成 `have step_k : ... := by ...`，禁止用单条 nlinarith/aesop 跳过多步中间论证；如实保留逻辑缺口并在 faithfulness_warnings 中注明。\n"
        "4. 每步附带一句简洁的 `backtranslation_zh`（将该 Lean 步骤忠实回译为中文）。\n"
        "5. 只输出合法 JSON：\n"
        '{"steps":[{"step":1,"original_text":"原步骤","lean_label":"step_1","lean_code":"have step_1 : ... := by ...","backtranslation_zh":"中文回译"}],"final_tactic":"exact ...","faithfulness_warnings":["..."]}'
    )
    user_parts = [f"题目：{question}", f"锁定 Lean 4 签名（不可更改）：\n{formal_statement}", f"可用导入：{import_note}", *([lemma_note] if lemma_note else []), f"用户证明文本：\n{proof_text}"]
    if (repair_brief or previous_error) and previous_body:
        diag_text = (repair_brief or previous_error or "")[:2000]
        user_parts.append(f"上一轮证明体：\n{previous_body}\n\n精准失败诊断（请仅修复卡壳步骤，禁止改变原论证意图或使用 sorry）：\n{diag_text}")
    return [{"role": "system", "content": system_msg}, {"role": "user", "content": "\n\n".join(user_parts)}]


def _human_summary(result: dict[str, Any], input_mode: str) -> str:
    status = result.get("review_status") or result.get("status")
    if status == "formally_verified":
        return "直接 Lean 4 证明已通过锁定签名编译与标准公理审计。"
    if status == "formal_draft_verified":
        return "锁定签名下的形式化复现已通过 Lean 4 内核与标准公理检查；请人工核对每步转译是否忠实于你的原证明。"
    if status == "formal_goals_remaining":
        step = result.get("first_failed_step")
        hint = f"（定位到第 {step} 步）" if step else ""
        extra = ""
        if result.get("omega_counterexamples"):
            extra += "；omega 发现整数反例，可能缺少必要条件"
        iso = (result.get("step_summary") or {}).get("isolated_passed") or 0
        if iso > 0:
            extra += f"；其余 {iso} 步在假设前步成立时可独立闭合"
        return f"Lean 4 检测到未闭合的证明目标{hint}{extra}，请结合 Goal State 检查缺口。"
    if status == "axiom_violation":
        return f"编译虽通过，但公理审计未通过（检测到非标准公理：{result.get('axioms')}）。"
    if status == "safety_rejected":
        return "证明代码被安全或反作弊护栏拦截：" + "；".join(result.get("violations") or [])
    if status == "autoformalization_failed":
        return "自动形式化转译失败，不代表你的证明有误；请改用直接 Lean 4 证明体或人工审核。"
    if status == "unavailable":
        return result.get("details") or "当前环境未配置 Lean 4 或 Mathlib 工作区。"
    if status == "tool_timeout":
        return result.get("details") or "Lean 4 内核校验超时。"
    if input_mode == "natural_language":
        return "自动形式化后的 Lean 4 代码未通过编译（可能是转译语法问题或推理缺口，请结合诊断信息与人工审核判断）。"
    if result.get("diagnoses_zh"):
        return result["diagnoses_zh"][0].get("summary_zh") or result.get("details") or "Lean 4 校验未通过。"
    return result.get("details") or "Lean 4 校验未通过。"


def resolve_template_signature(template_id: str) -> dict[str, Any]:
    tmpl = LOCKED_LEAN_TEMPLATES.get(template_id)
    if not tmpl:
        raise ValueError(f"未找到 Lean 锁定模板：{template_id}")
    return tmpl


def draft_locked_signature(
    *,
    question: str,
    imports: str = "",
    llm_caller=None,
    max_repair_rounds: int = 1,
) -> dict[str, Any]:
    """Use LLM to draft a candidate locked Lean 4 theorem header with syntax check and Chinese back-translation.

    Never persists or auto-locks the signature in the database.
    """
    q_text = (question or "").strip()
    if not q_text:
        raise ValueError("题目描述不能为空。")
    caller = llm_caller or _default_llm_caller()
    matched_lemmas, rec_imports = _retrieve_mathlib_context(q_text, limit=6)
    effective_imports = (imports or "").strip()
    if not effective_imports and rec_imports:
        from app.ai.lean_check import resolve_lean_workspace
        if resolve_lean_workspace()[0] is not None:
            effective_imports = "\n".join(f"import {m}" for m in rec_imports)
    import_note = effective_imports or "（无外部导入，仅用 Lean 4.19 Init 库，可把拓扑/实数概念抽象为 Type 参数与 Prop 谓词）"
    lemma_hint = ("\n本地 Mathlib 4.19 参考声明：\n" + "\n".join(f"- `{l['name']}` ({l['module']}): {l.get('signature', '')[:90]}" for l in matched_lemmas[:6])) if matched_lemmas else ""
    last_error = ""
    last_draft: dict[str, Any] = {}
    rounds_used = 0
    max_attempts = 1 + max(0, min(2, int(max_repair_rounds)))

    for attempt in range(max_attempts):
        rounds_used = attempt
        user_msg = f"题目描述：\n{q_text}\n\n可用导入：{import_note}{lemma_hint}"
        if last_error:
            user_msg += f"\n\n上一轮草案签名：\n{last_draft.get('formal_statement', '')}\nLean 4 语法预检报错：\n{last_error[:1500]}\n请修复类型或语法错误，保持与原题语义等价。"
        messages = [
            {
                "role": "system",
                "content": (
                    "你是 Lean 4.19 形式化命题专家。根据中文/LaTeX 题目起草一条精确的待锁定 `theorem ... := by` 签名头（不包含证明体）。\n"
                    "禁止使用 sorry、admit、axiom、#eval、IO、unsafe。\n"
                    "只输出合法 JSON：\n"
                    '{"formal_statement":"theorem name (...) : ... := by","theorem_name":"name","backtranslation_zh":"用中文准确复述该 Lean 签名表达的数学命题","assumptions_notes":["已显式化的前提或抽象"]}'
                ),
            },
            {"role": "user", "content": user_msg},
        ]
        raw = caller(
            messages=messages,
            max_retries=1,
            max_tokens=1000,
            timeout=25.0,
            response_format={"type": "json_object"},
            extra_body={"thinking": {"type": "disabled"}},
        )
        text = (raw or "").strip()
        fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, flags=re.DOTALL | re.IGNORECASE)
        if fence:
            text = fence.group(1).strip()
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            text = text[start : end + 1]
        data = json.loads(text)
        if not isinstance(data, dict) or not str(data.get("formal_statement") or "").strip():
            last_error = "返回 JSON 缺少 formal_statement 字段。"
            continue
        last_draft = data
        try:
            normalized_header, thm_name = validate_locked_signature(
                str(data.get("formal_statement") or ""),
                theorem_name=str(data.get("theorem_name") or "").strip() or None,
                imports=effective_imports,
            )
        except ValueError as exc:
            last_error = str(exc)
            continue

        sig_check = check_locked_signature_syntax(normalized_header, theorem_name=thm_name, imports=effective_imports)
        if sig_check.get("signature_checked") or sig_check.get("reason") in {"lean_not_found", "lake_not_found", "mathlib_workspace_not_configured"}:
            return {
                "formal_statement": normalized_header,
                "theorem_name": thm_name,
                "imports": effective_imports,
                "recommended_imports": rec_imports,
                "matched_lemmas": matched_lemmas[:6],
                "signature_checked": bool(sig_check.get("signature_checked")),
                "signature_check_note": sig_check.get("reason"),
                "backtranslation_zh": str(data.get("backtranslation_zh") or "").strip(),
                "assumptions_notes": [str(x) for x in (data.get("assumptions_notes") or []) if str(x).strip()],
                "repair_rounds_used": rounds_used,
                "warning": "此为 AI 起草的 Lean 4 签名草案，请务必先对照中文回译确认与原题等价，再手动点击锁定。",
            }
        last_error = str(sig_check.get("reason") or "签名语法预检未通过。")

    return {
        "formal_statement": str(last_draft.get("formal_statement") or "").strip(),
        "theorem_name": str(last_draft.get("theorem_name") or "").strip() or None,
        "imports": (imports or "").strip(),
        "signature_checked": False,
        "signature_check_note": last_error or "未能生成合法 Lean 4 签名。",
        "backtranslation_zh": str(last_draft.get("backtranslation_zh") or "").strip(),
        "assumptions_notes": [str(x) for x in (last_draft.get("assumptions_notes") or []) if str(x).strip()],
        "repair_rounds_used": rounds_used,
        "warning": "草案签名未通过 Lean 4 语法预检，请手工修正后再锁定。",
    }


def run_locked_lean_review(
    *,
    question: str,
    formal_statement: str,
    proof_text: str,
    theorem_name: str | None = None,
    imports: str = "",
    mode: Literal["auto", "lean", "natural_language"] = "auto",
    llm_caller=None,
    max_repair_rounds: int = 2,
    timeout_seconds: float = 12.0,
) -> dict[str, Any]:
    """Run locked-signature step-by-step Lean 4 review for direct Lean or natural-language proofs."""
    input_mode: Literal["lean", "natural_language"] = (
        detect_proof_input_mode(proof_text) if mode == "auto" else mode
    )
    if input_mode == "lean":
        verified = verify_locked_lean_proof(
            formal_statement,
            proof_text,
            theorem_name=theorem_name,
            imports=imports,
            timeout_seconds=timeout_seconds,
        )
        review_status = verified["status"]
        result = {
            **verified,
            "input_mode": "lean",
            "review_status": review_status,
            "auto_confirm_eligible": bool(review_status == "formally_verified" and verified.get("axioms_ok")),
            "repair_rounds_used": 0,
            "faithfulness_warnings": [],
            "disclaimer": "直接 Lean 4 模式：证明体由用户直接提交，经服务端锁定签名与公理审计。",
        }
        result["summary_zh"] = _human_summary(result, input_mode)
        return result

    caller = llm_caller or _default_llm_caller()
    import_lines = [ln.strip() for ln in (imports or "").splitlines() if ln.strip()]
    header_line_count = len(import_lines) + (1 if import_lines else 0) + len((formal_statement or "").strip().splitlines())
    mathlib_lemmas, _ = _retrieve_mathlib_context(f"{question} {formal_statement}", limit=8) if "Mathlib" in (imports or "") else ([], [])
    faithfulness_warnings: list[str] = []
    previous_error: str | None = None
    previous_body: str | None = None
    repair_brief: str | None = None
    last_assembled_body = ""
    last_verified: dict[str, Any] | None = None
    rounds_used = 0
    max_attempts = 1 + max(0, min(3, int(max_repair_rounds)))

    for attempt in range(max_attempts):
        rounds_used = attempt
        messages = _translate_prompt(
            question=question,
            formal_statement=formal_statement,
            proof_text=proof_text,
            imports=imports,
            previous_error=previous_error,
            previous_body=previous_body,
            mathlib_lemmas=mathlib_lemmas,
            repair_brief=repair_brief,
        )
        try:
            raw = caller(
                messages=messages,
                max_retries=1,
                max_tokens=1600,
                timeout=30.0,
                response_format={"type": "json_object"},
                extra_body={"thinking": {"type": "disabled"}},
            )
            translation = _parse_translation_json(raw)
        except Exception as exc:
            if last_verified is not None:
                break
            out = {
                "status": "autoformalization_failed",
                "review_status": "autoformalization_failed",
                "input_mode": "natural_language",
                "evidence_type": "formal_verification",
                "method": "lean_locked_signature_autoformalize",
                "theorem_name": theorem_name,
                "formal_statement": formal_statement,
                "auto_confirm_eligible": False,
                "repair_rounds_used": rounds_used,
                "faithfulness_warnings": faithfulness_warnings,
                "steps": [],
                "first_failed_step": None,
                "unsolved_goals": [],
                "axioms": [],
                "axioms_ok": False,
                "details": f"自动形式化转译失败：{exc}",
                "disclaimer": "自动形式化转译失败不代表原证明有误；请人工审核或改用直接 Lean 4 证明。",
            }
            out["summary_zh"] = _human_summary(out, input_mode)
            return out

        faithfulness_warnings = [str(w) for w in (translation.get("faithfulness_warnings") or []) if str(w).strip()]
        assembled_body, step_metadata = _assemble_translated_body(translation, header_line_count)
        if not assembled_body.strip():
            previous_error = "steps 为空，请至少输出一条 Lean 4 证明步骤。"
            previous_body = ""
            continue

        verified = verify_locked_lean_proof(
            formal_statement,
            assembled_body,
            theorem_name=theorem_name,
            imports=imports,
            timeout_seconds=timeout_seconds,
            step_metadata=step_metadata,
        )
        last_verified = verified
        last_assembled_body = assembled_body
        if verified["status"] in {"formally_verified", "unavailable", "tool_timeout", "invalid_signature", "safety_rejected"}:
            break
        previous_error = verified.get("raw_output") or verified.get("details") or ""
        previous_body = assembled_body
        g_fail = verified.get("goal_before_failure")
        if g_fail and g_fail.get("target"):
            hyps = "\n".join(f"{h['name']} : {h['type']}" for h in (g_fail.get("hypotheses") or [])[:12])
            d_zh = ((verified.get("diagnoses_zh") or [{}])[0] or {}).get("summary_zh") or ""
            tgt_lemmas, _ = _retrieve_mathlib_context(g_fail["target"], limit=4) if "Mathlib" in (imports or "") else ([], [])
            l_hint = "\n".join(f"- {it['name']}: {it.get('signature','')[:80]}" for it in tgt_lemmas)
            repair_brief = f"首错步骤：第 {verified.get('first_failed_step') or '?'} 步\n诊断：{d_zh}\n失败前上下文：\n{hyps}\n⊢ {g_fail['target']}" + (f"\n目标相关引理：\n{l_hint}" if l_hint else "")
        else:
            repair_brief = None

    if last_verified is None:
        out = {
            "status": "autoformalization_failed",
            "review_status": "autoformalization_failed",
            "input_mode": "natural_language",
            "evidence_type": "formal_verification",
            "method": "lean_locked_signature_autoformalize",
            "theorem_name": theorem_name,
            "formal_statement": formal_statement,
            "auto_confirm_eligible": False,
            "repair_rounds_used": rounds_used,
            "faithfulness_warnings": faithfulness_warnings,
            "steps": [],
            "first_failed_step": None,
            "unsolved_goals": [],
            "axioms": [],
            "axioms_ok": False,
            "details": "未能生成可编译的 Lean 4 证明步骤。",
            "disclaimer": "自动形式化转译失败不代表原证明有误。",
        }
        out["summary_zh"] = _human_summary(out, input_mode)
        return out

    shortcut_detected, shortcut_reason = detect_proof_shortcutting(proof_text, last_assembled_body, last_verified.get("steps") or [])
    if shortcut_detected and shortcut_reason and shortcut_reason not in faithfulness_warnings:
        faithfulness_warnings.append(shortcut_reason)
    review_status = "formal_draft_verified" if last_verified["status"] == "formally_verified" else last_verified["status"]
    out = {
        **last_verified,
        "input_mode": "natural_language",
        "review_status": review_status,
        "method": "lean_locked_signature_autoformalize",
        "auto_confirm_eligible": False,
        "repair_rounds_used": rounds_used,
        "shortcut_detected": shortcut_detected,
        "shortcut_reason": shortcut_reason,
        "faithfulness_warnings": faithfulness_warnings,
        "disclaimer": "自然语言自动形式化仅作辅助复核，即使 Lean 编译通过也标记为 formal_draft_verified，绝不自动覆盖人工正确性审核。",
    }
    out["summary_zh"] = _human_summary(out, input_mode)
    return out
