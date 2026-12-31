"""Controlled math verification tools and bounded agent runtime endpoints."""
from __future__ import annotations

import json
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.agent_controller import extract_calculus_request
from app.ai.exact_calculus import differentiate_polynomial, integrate_polynomial_definite, verify_polynomial_identity
from app.ai.exact_math import ExactMathError, check_identity, evaluate_exact
from app.ai.symbolic_math import SymbolicTimeoutError, dispatch_symbolic_math, execute_symbolic_math_safe
from app.ai.tool_capabilities import capability_snapshot
from app.database import get_db
from app.models.agent_failed_path import AgentFailedPath
from app.models.agent_verification_report import AgentVerificationReport
from app.models.ai_task_status import AITaskStatus

router = APIRouter()


def _ai():
    import app.api.ai as ai_mod
    return ai_mod


class ExactMathRequest(BaseModel):
    expression: str


class ExactCalculusRequest(BaseModel):
    operation: str
    expression: str
    variable: str = "x"
    lower: str | int | None = None
    upper: str | int | None = None


class SymbolicMathRequest(BaseModel):
    operation: str
    expression: str | None = None
    equation: str | None = None
    variable: str = "x"
    variables: list[str] | None = None
    func_name: str = "y"
    point: str | int | float = "0"
    point_map: dict[str, str | int | float] | None = None
    direction: str = "+-"
    order: int | None = None
    lower: str | int | float | None = None
    upper: str | int | float | None = None
    matrix: list[list] | None = None
    matrix_a: list[list] | None = None
    vector_b: list | None = None
    constraints: list[str] | None = None
    left: str | None = None
    right: str | None = None


class LeanCheckRequest(BaseModel):
    theorem: str


class LeanReviewRequest(BaseModel):
    question: str = Field(default="", max_length=4000)
    proof: str = Field(min_length=1, max_length=16000)
    template_id: str | None = None
    formal_statement: str | None = None
    formal_theorem_name: str | None = None
    formal_imports: str = ""
    mode: str = "auto"


class LeanDraftSignatureRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    imports: str = ""


class LeanSkeletonRequest(BaseModel):
    formal_statement: str = Field(min_length=1, max_length=4000)
    imports: str = ""


class LeanCursorRequest(BaseModel):
    formal_statement: str = Field(min_length=1, max_length=4000)
    proof: str = Field(default="", max_length=16000)
    line: int = Field(default=1, ge=1)
    column: int = Field(default=0, ge=0)
    formal_imports: str = ""
    formal_theorem_name: str | None = None


class LeanHintRequest(BaseModel):
    formal_statement: str = Field(min_length=1, max_length=4000)
    proof: str = Field(default="", max_length=16000)
    level: int = Field(default=1, ge=1, le=3)
    line: int | None = Field(default=None, ge=1)
    formal_imports: str = ""
    formal_theorem_name: str | None = None
    question: str = Field(default="", max_length=4000)


class CounterexampleCatalogRequest(BaseModel):
    query: str = ""
    domain: str | None = None
    limit: int = Field(default=4, ge=1, le=12)


class IdentityCheckRequest(BaseModel):
    left: str
    right: str
    start: int = -10
    end: int = 10


class AgentPlanRequest(BaseModel):
    question: str
    evidence: list[dict] = Field(default_factory=list)
    iterations: int = 0
    parameters: dict = Field(default_factory=dict)


class AgentStepRequest(BaseModel):
    question: str
    request_id: str | None = None
    action: str | None = None
    parameters: dict = Field(default_factory=dict)
    evidence: list[dict] = Field(default_factory=list)
    iterations: int = 0
    approved_plan: dict | None = None


class AgentRunRequest(BaseModel):
    question: str
    request_id: str | None = None
    max_steps: int = 3
    max_elapsed_seconds: float = Field(default=180.0, gt=0, le=600)
    parameters: dict = Field(default_factory=dict)


class AgentResumeRequest(BaseModel):
    parameters: dict = Field(default_factory=dict)


def record_verification(db: Session, request_id: str, result: dict):
    subject = str(
        result.get("theorem")
        or result.get("expression")
        or result.get("equation")
        or result.get("left")
        or result.get("operation")
        or "tool result"
    )
    db.add(AgentVerificationReport(
        request_id=request_id,
        evidence_type=str(result.get("evidence_type", "tool")),
        status=str(result.get("status", "unknown")),
        subject=subject,
        details=json.dumps(result, ensure_ascii=False),
    ))


def record_failed_path(db: Session, request_id: str, action: str, reason: str, details: str | None = None):
    db.add(AgentFailedPath(request_id=request_id, action=action, reason=reason, details=details))


@router.post("/tools/exact-arithmetic")
def exact_arithmetic(request: ExactMathRequest):
    """Run bounded exact arithmetic; this endpoint never executes arbitrary code."""
    try:
        return evaluate_exact(request.expression)
    except ExactMathError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/tools/exact-calculus")
def exact_calculus(request: ExactCalculusRequest):
    try:
        if request.operation in {"differentiate", "derivative"}:
            return differentiate_polynomial(request.expression, variable=request.variable)
        if request.operation in {"integrate_definite", "definite_integral"}:
            if request.lower is None or request.upper is None:
                raise ExactMathError("定积分需要 lower 和 upper 两个上下限。")
            return integrate_polynomial_definite(request.expression, request.lower, request.upper, variable=request.variable)
        raise ExactMathError("operation 只支持 differentiate 或 integrate_definite。")
    except ExactMathError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/tools/polynomial-identity")
def polynomial_identity(request: IdentityCheckRequest):
    try:
        return verify_polynomial_identity(request.left, request.right)
    except ExactMathError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/tools/symbolic")
def symbolic_math_tool(request: SymbolicMathRequest):
    """Run bounded AST-whitelisted SymPy symbolic calculus, linear algebra, ODE, or equation verification."""
    try:
        payload = {k: v for k, v in request.model_dump().items() if v is not None}
        return execute_symbolic_math_safe(request.operation, payload)
    except SymbolicTimeoutError as exc:
        raise HTTPException(status_code=408, detail=str(exc)) from exc
    except ExactMathError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/tools/capabilities")
def tool_capabilities():
    return capability_snapshot()


@router.post("/tools/lean-check")
def lean_check(request: LeanCheckRequest):
    try:
        return _ai().check_known_theorem(request.theorem)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/tools/lean-templates")
def lean_templates():
    from app.ai.lean_check import list_locked_templates

    items = list_locked_templates()
    return {"items": items, "total": len(items)}


@router.post("/tools/lean-review")
def lean_review_tool(request: LeanReviewRequest):
    from app.ai.lean_review import resolve_template_signature, run_locked_lean_review

    if request.mode not in {"auto", "lean", "natural_language"}:
        raise HTTPException(status_code=422, detail="mode 仅支持 auto、lean 或 natural_language。")
    statement = request.formal_statement or ""
    thm_name = request.formal_theorem_name
    imports = request.formal_imports or ""
    question = request.question or ""
    if request.template_id:
        try:
            tmpl = resolve_template_signature(request.template_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        statement = statement.strip() or tmpl["formal_statement"]
        thm_name = thm_name or tmpl["theorem_name"]
        imports = imports or tmpl["imports"]
        question = question or tmpl["statement_zh"]
    if not statement.strip():
        raise HTTPException(status_code=422, detail="请提供 template_id 或锁定的 formal_statement 签名。")
    return run_locked_lean_review(
        question=question or statement,
        formal_statement=statement,
        proof_text=request.proof,
        theorem_name=thm_name,
        imports=imports,
        mode=request.mode,
    )


@router.post("/tools/lean-draft-signature")
def lean_draft_signature(request: LeanDraftSignatureRequest):
    from app.ai.lean_review import draft_locked_signature

    try:
        return draft_locked_signature(question=request.question, imports=request.imports)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"AI 起草 Lean 签名失败：{exc}") from exc


@router.post("/tools/lean-skeleton")
def lean_skeleton(request: LeanSkeletonRequest):
    from app.ai.lean_check import generate_lean_skeleton

    try:
        return generate_lean_skeleton(request.formal_statement, imports=request.imports)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/tools/lean-goal")
def lean_goal(request: LeanCursorRequest):
    from app.ai.lean_lsp import LeanLSPError, LeanLSPTimeoutError, lsp_query_goal

    try:
        return lsp_query_goal(
            request.formal_statement,
            request.proof,
            request.line,
            request.column,
            imports=request.formal_imports,
            theorem_name=request.formal_theorem_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LeanLSPTimeoutError as exc:
        raise HTTPException(status_code=408, detail=str(exc)) from exc
    except LeanLSPError as exc:
        return {"status": "unavailable", "reason": str(exc), "goals": [], "primary_goal": None, "suggested_tactics": [], "diagnostics_on_line": []}


@router.post("/tools/lean-hover")
def lean_hover(request: LeanCursorRequest):
    from app.ai.lean_lsp import LeanLSPError, LeanLSPTimeoutError, lsp_query_hover

    try:
        return lsp_query_hover(
            request.formal_statement,
            request.proof,
            request.line,
            request.column,
            imports=request.formal_imports,
            theorem_name=request.formal_theorem_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LeanLSPTimeoutError as exc:
        raise HTTPException(status_code=408, detail=str(exc)) from exc
    except LeanLSPError as exc:
        return {"status": "unavailable", "reason": str(exc), "contents": ""}


@router.get("/tools/mathlib-search")
def mathlib_search(q: str = "", limit: int = 8):
    from app.ai.mathlib_index import mathlib_index_stats, search_mathlib_lemmas

    if not q.strip():
        return {"items": [], "recommended_imports": [], "stats": mathlib_index_stats()}
    return search_mathlib_lemmas(q.strip(), limit=max(1, min(20, int(limit))))


@router.post("/tools/mathlib-index/build")
def mathlib_index_build(force: bool = False):
    from app.ai.mathlib_index import build_mathlib_index

    return build_mathlib_index(force=force)


@router.post("/tools/lean-hint")
def lean_hint(request: LeanHintRequest):
    from app.ai.lean_tutor import generate_socratic_lean_hint

    try:
        return generate_socratic_lean_hint(
            request.formal_statement,
            request.proof,
            level=request.level,
            line=request.line,
            imports=request.formal_imports,
            theorem_name=request.formal_theorem_name,
            question=request.question,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/tools/counterexample-catalog")
def counterexample_catalog(request: CounterexampleCatalogRequest):
    from app.ai.counterexamples import search_counterexamples

    return search_counterexamples(request.query, domain=request.domain, limit=request.limit)


@router.post("/tools/counterexample-search")
def counterexample_search(request: IdentityCheckRequest):
    try:
        return check_identity(request.left, request.right, start=request.start, end=request.end)
    except ExactMathError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/agent/plan")
def agent_plan(request: AgentPlanRequest):
    try:
        return _ai().plan_next_action(
            request.question,
            evidence=request.evidence,
            iterations=request.iterations,
            parameters=request.parameters,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/agent/step")
def agent_step(request: AgentStepRequest, db: Session = Depends(get_db)):
    """Plan and execute one allowlisted agent action."""
    ai_mod = _ai()
    request_id = request.request_id or uuid4().hex[:12]
    try:
        plan = ai_mod.plan_next_action(
            request.question,
            evidence=request.evidence,
            iterations=request.iterations,
            parameters=request.parameters,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    approved_plan = request.approved_plan
    if approved_plan:
        action = request.action or approved_plan.get("action")
        if action != approved_plan.get("action") or action not in plan["allowed_actions"]:
            raise HTTPException(status_code=422, detail="action 与已批准计划不一致或不在动作白名单中。")
        plan = approved_plan
    else:
        action = request.action or plan["action"]
    if action != plan["action"] and action not in plan["allowed_actions"]:
        raise HTTPException(status_code=422, detail="action 不在受限动作白名单中。")
    parameters = dict(plan.get("parameters") or {})
    parameters.update(request.parameters or {})
    if action == "exact_calculus":
        aliases = {"derivative": "differentiate", "求导": "differentiate", "definite_integral": "integrate_definite", "定积分": "integrate_definite"}
        parameters["operation"] = aliases.get(parameters.get("operation"), parameters.get("operation"))
    ai_mod.set_task_status(request_id, "running", f"执行动作：{action}", db=db, question=request.question)
    try:
        if action == "retrieve_knowledge":
            matched = ai_mod.safe_semantic_retrieve_concepts(db, request.question)
            sources = ai_mod.retrieve_audited_sources(db, request.question, matched)
            result = {
                "status": "retrieved",
                "concepts": [
                    {"id": item["concept"].id, "name": item["concept"].name, "type": item["concept"].type, "similarity": item.get("similarity", 0.0)}
                    for item in matched
                ],
                "sources": sources,
                "evidence_type": "knowledge_retrieval",
                "assumptions": "仅返回本地知识库命中与人工审核片段；未命中不代表相关知识不存在。",
            }
        elif action == "draft_proof":
            question = str(parameters.get("question") or request.question)
            concepts = parameters.get("concepts") or []
            sources = parameters.get("sources") or []
            draft = ai_mod.call_deepseek(
                messages=[
                    {"role": "system", "content": "你是严谨的数学助教。根据题目和提供的已审核依据写出分步证明草稿；明确列出假设和定理条件，不要声称已验证。若条件不足，指出缺失项。"},
                    {"role": "user", "content": f"题目：{question}\n已检索知识点：{json.dumps(concepts, ensure_ascii=False)}\n已审核教材片段：{json.dumps(sources, ensure_ascii=False)}"},
                ],
                max_retries=1,
                max_tokens=1800,
                circuit_enabled=True,
            )
            result = {"status": "draft_ready", "proof": draft, "artifact_type": "model_generated_draft", "assumptions": "模型生成草稿，尚未验证数学正确性。"}
        elif action == "exact_arithmetic":
            expression = parameters.get("expression")
            if not expression:
                raise HTTPException(status_code=422, detail="exact_arithmetic 需要 expression 参数。")
            result = evaluate_exact(str(expression))
        elif action == "exact_calculus":
            operation = parameters.get("operation")
            expression = parameters.get("expression")
            if not expression:
                raise HTTPException(status_code=422, detail="exact_calculus 需要 expression 参数。")
            if operation == "differentiate":
                result = differentiate_polynomial(str(expression), variable=str(parameters.get("variable", "x")))
            elif operation == "integrate_definite":
                if parameters.get("lower") is None or parameters.get("upper") is None:
                    raise HTTPException(status_code=422, detail="定积分需要 lower 和 upper 两个上下限。")
                result = integrate_polynomial_definite(str(expression), parameters["lower"], parameters["upper"], variable=str(parameters.get("variable", "x")))
            else:
                raise HTTPException(status_code=422, detail="exact_calculus operation 无效。")
        elif action == "symbolic_math":
            operation = parameters.get("operation")
            if not operation:
                raise HTTPException(status_code=422, detail="symbolic_math 需要 operation 参数。")
            try:
                result = execute_symbolic_math_safe(str(operation), parameters)
            except SymbolicTimeoutError as exc:
                ai_mod.record_failed_path(db, request_id, action, "tool_timeout", str(exc))
                db.commit()
                result = {
                    "status": "tool_timeout",
                    "evidence_type": "symbolic_math",
                    "operation": str(operation),
                    "detail": str(exc),
                }
        elif action == "polynomial_identity":
            if not parameters.get("left") or not parameters.get("right"):
                raise HTTPException(status_code=422, detail="多项式恒等式检查需要 left 和 right。")
            result = verify_polynomial_identity(str(parameters["left"]), str(parameters["right"]))
        elif action == "counterexample_search":
            if not parameters.get("left") or not parameters.get("right"):
                raise HTTPException(status_code=422, detail="counterexample_search 需要 left 和 right 参数。")
            bounds = parameters.get("range", [-10, 10])
            result = check_identity(str(parameters["left"]), str(parameters["right"]), start=int(bounds[0]), end=int(bounds[1]))
        elif action == "lean_check":
            theorem = parameters.get("theorem")
            if not theorem:
                raise HTTPException(status_code=422, detail="lean_check 需要已登记的 theorem 参数。")
            result = ai_mod.check_known_theorem(str(theorem))
        elif action == "counterexample_catalog":
            from app.ai.counterexamples import search_counterexamples

            catalog = search_counterexamples(
                str(parameters.get("query") or request.question),
                domain=parameters.get("domain"),
                limit=int(parameters.get("limit") or 4),
            )
            result = {
                **catalog,
                "status": "computed" if catalog["items"] else "inconclusive",
                "evidence_type": "counterexample_catalog",
                "method": "curated_counterexample_catalog",
            }
        elif action == "lean_review":
            from app.ai.lean_review import resolve_template_signature, run_locked_lean_review

            statement = str(parameters.get("formal_statement") or "")
            thm_name = parameters.get("formal_theorem_name")
            imports = str(parameters.get("formal_imports") or "")
            if parameters.get("template_id"):
                tmpl = resolve_template_signature(str(parameters["template_id"]))
                statement = statement or tmpl["formal_statement"]
                thm_name = thm_name or tmpl["theorem_name"]
                imports = imports or tmpl["imports"]
            if not statement or not parameters.get("proof"):
                raise HTTPException(status_code=422, detail="lean_review 需要锁定签名（formal_statement 或 template_id）及 proof。")
            result = run_locked_lean_review(
                question=request.question,
                formal_statement=statement,
                proof_text=str(parameters["proof"]),
                theorem_name=thm_name,
                imports=imports,
                mode=str(parameters.get("mode") or "auto"),
            )
        elif action == "review_proof":
            proof = parameters.get("proof")
            if not proof:
                raise HTTPException(status_code=422, detail="review_proof 需要 proof 参数。")
            review = ai_mod.analyze_proof(ai_mod.ProofAnalyzeRequest(question=request.question, proof=str(proof)), db)
            result = {
                "status": "local_rule_reviewed" if review.get("review_source") == "local_rule_fallback" else "model_reviewed",
                "review": review,
                "assumptions": "审查结果不是形式化证明；本地规则审查只检查文本结构。",
            }
        elif action == "revise_answer":
            answer = parameters.get("answer")
            feedback = parameters.get("feedback")
            if not answer or not feedback:
                raise HTTPException(status_code=422, detail="revise_answer 需要 answer 和 feedback 参数。")
            revised = ai_mod.call_deepseek(
                messages=[
                    {"role": "system", "content": "你是严谨的中文数学教师。根据审查意见修订答案，只输出修订后的答案；不要声称已经形式化验证。"},
                    {"role": "user", "content": f"题目：{request.question}\n原答案：{answer}\n审查意见：{feedback}"},
                ],
                max_retries=1,
                max_tokens=1800,
                circuit_enabled=True,
            )
            result = {"status": "model_revised", "answer": revised, "assumptions": "修订稿仍需重新审查或独立验证。"}
        elif action == "review_revise_review":
            proof = parameters.get("proof")
            if not proof:
                raise HTTPException(status_code=422, detail="review_revise_review 需要 proof 参数。")
            first_review = ai_mod.analyze_proof(ai_mod.ProofAnalyzeRequest(question=request.question, proof=str(proof)), db)
            if first_review.get("review_source") == "local_rule_fallback":
                result = {"status": "local_rule_reviewed", "review": first_review, "revised": False, "assumptions": "本地结构审查不触发模型自动修订，也不构成数学正确性证明。"}
            elif first_review.get("valid"):
                result = {"status": "model_reviewed", "review": first_review, "revised": False, "assumptions": "模型审查未发现问题，仍不是形式化证明。"}
            else:
                revised = ai_mod.call_deepseek(
                    messages=[
                        {"role": "system", "content": "你是严谨的中文数学教师。根据审查意见修订证明，只输出修订后的证明；不要声称已经形式化验证。"},
                        {"role": "user", "content": f"题目：{request.question}\n原证明：{proof}\n审查意见：{json.dumps(first_review, ensure_ascii=False)}"},
                    ],
                    max_retries=1,
                    max_tokens=1800,
                    circuit_enabled=True,
                )
                second_review = ai_mod.analyze_proof(ai_mod.ProofAnalyzeRequest(question=request.question, proof=str(revised)), db)
                result = {
                    "status": "model_reviewed_after_revision",
                    "revised_proof": revised,
                    "first_review": first_review,
                    "second_review": second_review,
                    "assumptions": "最多执行一次模型修订；结果仍需独立或人工验证。",
                }
        elif action == "request_clarification":
            result = {"status": "needs_clarification", "missing": parameters.get("missing", []), "message": "继续执行前需要补充缺失信息。"}
        elif action == "stop_inconclusive":
            result = {"status": "inconclusive", "message": plan["reason"]}
        else:
            result = {"status": "awaiting_tool", "action": action, "message": "该动作已被规划，但当前版本尚未接入对应执行器。"}
        if result.get("evidence_type") or result.get("status") in {"model_reviewed", "local_rule_reviewed", "model_revised", "model_reviewed_after_revision"}:
            ai_mod.record_verification(db, request_id, result)
        ai_mod.set_task_status(request_id, "tool_completed", f"动作完成：{action}", db=db, question=request.question, result={"action": action, "tool_result": result})
        return {
            "request_id": request_id,
            "plan": plan,
            "action": action,
            "result": result,
            "completed": result.get("status") in {"computed", "counterexample_found", "formally_verified", "symbolically_verified"},
        }
    except HTTPException:
        ai_mod.record_failed_path(db, request_id, action, "invalid_parameters")
        db.commit()
        ai_mod.set_task_status(request_id, "failed", f"动作参数无效：{action}", db=db, question=request.question)
        raise
    except ExactMathError as exc:
        ai_mod.record_failed_path(db, request_id, action, "tool_error", str(exc))
        db.commit()
        ai_mod.set_task_status(request_id, "failed", f"动作执行失败：{action}", str(exc), db=db, question=request.question)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        ai_mod.record_failed_path(db, request_id, action, "tool_error", str(exc))
        db.commit()
        ai_mod.set_task_status(request_id, "failed", f"动作参数无效：{action}", str(exc), db=db, question=request.question)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        ai_mod.record_failed_path(db, request_id, action, "action_execution_failed", str(exc)[:1000])
        db.commit()
        ai_mod.set_task_status(request_id, "failed", f"动作执行失败：{action}", str(exc)[:1000], db=db, question=request.question)
        raise HTTPException(status_code=503, detail=f"动作执行失败：{type(exc).__name__}") from exc


@router.post("/agent/run")
def agent_run(request: AgentRunRequest, db: Session = Depends(get_db)):
    return _ai()._execute_agent_run(request, db)


@router.post("/agent/{request_id}/resume")
def resume_agent(request_id: str, request: AgentResumeRequest, db: Session = Depends(get_db)):
    task = db.query(AITaskStatus).filter(AITaskStatus.request_id == request_id).first()
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在。")
    saved = json.loads(task.result_json or "{}")
    if saved.get("status") != "needs_clarification":
        raise HTTPException(status_code=409, detail="当前仅支持继续等待补充条件的任务。")
    previous = saved.get("trace", [])
    missing = previous[-1].get("result", {}).get("missing", []) if previous else []
    if not request.parameters or any(key not in missing for key in request.parameters):
        raise HTTPException(status_code=422, detail="只能补充本任务列出的缺失参数。")
    state = saved.get("resume_state")
    if not state:
        raise HTTPException(status_code=409, detail="旧任务没有恢复状态，请新建任务。")
    if state["max_elapsed_seconds"] <= 0:
        raise HTTPException(status_code=409, detail="原任务执行时间预算已耗尽。")
    inferred = extract_calculus_request(task.question, state["parameters"]) or {}
    parameters = {**inferred, **state["parameters"], **request.parameters}
    claimed = db.query(AITaskStatus).filter(
        AITaskStatus.request_id == request_id,
        AITaskStatus.status == "succeeded",
        AITaskStatus.result_json == task.result_json,
    ).update({AITaskStatus.status: "running", AITaskStatus.stage: "正在恢复受控任务"}, synchronize_session=False)
    db.commit()
    if claimed != 1:
        raise HTTPException(status_code=409, detail="任务状态已变化或正在恢复，请刷新后重试。")
    return _ai()._execute_agent_run(
        AgentRunRequest(
            question=task.question,
            request_id=request_id,
            max_steps=state["max_steps"],
            max_elapsed_seconds=state["max_elapsed_seconds"],
            parameters=parameters,
        ),
        db,
        saved,
    )


def _execute_agent_run(request: AgentRunRequest, db: Session, resume: dict | None = None):
    """Run a bounded local agent loop and persist every action as a task event."""
    ai_mod = _ai()
    if request.max_steps < 1 or request.max_steps > 8:
        raise HTTPException(status_code=422, detail="max_steps 必须在 1 到 8 之间。")
    request_id = request.request_id or uuid4().hex[:12]
    if resume is None and db.query(AITaskStatus).filter(AITaskStatus.request_id == request_id).first() is not None:
        raise HTTPException(status_code=409, detail="request_id 已存在；请为本次任务使用新的标识。")
    evidence: list[dict] = [item for item in (resume or {}).get("evidence", []) if item.get("status") != "needs_clarification"]
    trace: list[dict] = list((resume or {}).get("trace", []))
    parameters = dict(request.parameters or {})
    ai_mod.set_task_status(request_id, "running", "开始受控智能体循环", db=db, question=request.question)
    terminal_status = "inconclusive"
    loop_started = ai_mod.time.monotonic()
    stop_reason = None
    executed_actions: set[str] = set()
    active_attempt = None
    action_started = loop_started
    try:
        for iteration in range(len(trace), request.max_steps):
            if ai_mod.time.monotonic() - loop_started >= request.max_elapsed_seconds:
                terminal_status = "budget_exhausted"
                stop_reason = "elapsed_time_budget"
                break
            plan = ai_mod.plan_next_action(request.question, evidence=evidence, iterations=iteration, parameters=parameters)
            action = plan["action"]
            action_parameters = {**plan.get("parameters", {}), **parameters}
            action_key = json.dumps({"action": action, "parameters": action_parameters}, sort_keys=True, ensure_ascii=False)
            if action_key in executed_actions:
                terminal_status = "inconclusive"
                stop_reason = "repeated_action"
                break
            executed_actions.add(action_key)
            action_started = ai_mod.time.monotonic()
            active_attempt = {"iteration": iteration, "action": action, "parameters": action_parameters}
            step_result = ai_mod.agent_step(
                AgentStepRequest(
                    question=request.question,
                    request_id=request_id,
                    action=action,
                    parameters=action_parameters,
                    evidence=evidence,
                    iterations=iteration,
                    approved_plan=plan,
                ),
                db,
            )
            result = step_result["result"]
            active_attempt = None
            trace.append({
                "iteration": iteration,
                "action": action,
                "parameters": action_parameters,
                "duration_seconds": round(ai_mod.time.monotonic() - action_started, 6),
                "result": result,
            })
            evidence.append({**result, "action": action, "result": result})
            status = result.get("status")
            if status == "needs_clarification":
                terminal_status = "needs_clarification"
                break
            if status in {"computed", "formally_verified", "symbolically_verified"}:
                terminal_status = "completed_with_evidence"
                break
            if status in {"counterexample_found", "identity_disproved"}:
                terminal_status = "refuted"
                break
            if status in {"no_counterexample_in_range", "formal_check_failed", "unavailable", "tool_timeout"}:
                terminal_status = "inconclusive"
                break
            if status in {"model_reviewed", "model_reviewed_after_revision", "local_rule_reviewed", "inconclusive"}:
                terminal_status = "inconclusive"
                break
        else:
            terminal_status = "budget_exhausted"
            stop_reason = "step_budget"
        budget = {
            "max_steps": request.max_steps,
            "max_elapsed_seconds": request.max_elapsed_seconds,
            "elapsed_seconds": round(ai_mod.time.monotonic() - loop_started, 3),
            "enforcement": "between_actions",
        }
        resume_state = {
            "parameters": parameters,
            "max_steps": request.max_steps,
            "max_elapsed_seconds": max(0.0, request.max_elapsed_seconds - (ai_mod.time.monotonic() - loop_started)),
        }
        ai_mod.set_task_status(
            request_id,
            "succeeded",
            f"智能体循环结束：{terminal_status}",
            db=db,
            question=request.question,
            result={"status": terminal_status, "trace": trace, "evidence": evidence, "stop_reason": stop_reason, "budget": budget, "resume_state": resume_state},
        )
        return {
            "request_id": request_id,
            "status": terminal_status,
            "trace": trace,
            "evidence": evidence,
            "steps": len(trace),
            "stop_reason": stop_reason,
            "budget": budget,
        }
    except ExactMathError as exc:
        ai_mod.set_task_status(request_id, "failed", "智能体工具执行失败", str(exc), db=db, question=request.question)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        ai_mod.record_failed_path(db, request_id, "agent_run", "action_execution_failed", str(exc)[:1000])
        db.commit()
        if active_attempt is not None:
            active_attempt = {
                **active_attempt,
                "status": "failed",
                "error": str(exc)[:1000],
                "duration_seconds": round(ai_mod.time.monotonic() - action_started, 6),
            }
        failed_result = {
            "request_id": request_id,
            "status": "failed",
            "trace": trace,
            "evidence": evidence,
            "steps": len(trace),
            "error": str(exc),
            "failed_attempt": active_attempt,
        }
        ai_mod.set_task_status(request_id, "failed", "智能体动作执行失败", str(exc)[:1000], db=db, question=request.question, result=failed_result)
        return failed_result
