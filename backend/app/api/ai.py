"""Core AI Q&A, streaming, DeepSeek client orchestration, proof analysis, and router facade.

Sub-domains are split into cohesive modules and mounted on this router:
- ``app.api.ai_answers``: answer history, feedback, human review, evaluation, evidence
- ``app.api.ai_ops``: admin auth, security alerts, task status/claims/subgoals, logs, retries, metrics
- ``app.api.ai_tools``: controlled math tools and bounded agent runtime
- ``app.api.ai_graph``: knowledge graph expansion and candidate validation workflow
- ``app.api.ai_retrieval``: concept/problem/source/note retrieval and prompt formatters
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
import queue
import threading
import time
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from openai import APIConnectionError, APIStatusError, APITimeoutError, RateLimitError
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.agent_controller import extract_calculus_request, plan_next_action, wants_step_derivation
from app.ai.analyzer import (
    backup_client,
    backup_model,
    client,
    primary_api_key,
    primary_base_url,
    primary_model,
    primary_timeout,
    thinking_model,
    thinking_timeout,
)
from app.ai.answer_links import build_answer_links
from app.ai.answer_quality import evaluate_answer, quality_retry_instruction
from app.ai.circuit_breaker import (
    before_call,
    failure as circuit_failure,
    snapshot as circuit_snapshot,
    success as circuit_success,
)
from app.ai.concept_matcher import (
    RELATION_PRIORITY,
    find_concept_by_name_or_alias,
    normalize_relation,
    search_similar_problems,
    semantic_retrieve_concepts,
)
from app.ai.exact_calculus import (
    differentiate_polynomial,
    integrate_polynomial_definite,
    polynomial_latex,
    verify_polynomial_identity,
)
from app.ai.exact_math import ExactMathError, check_identity, evaluate_exact
from app.ai.symbolic_math import SymbolicTimeoutError, dispatch_symbolic_math, execute_symbolic_math_safe, format_symbolic_answer
from app.ai.formula_validator import repair_formula
from app.ai.lean_check import check_known_theorem
from app.ai.local_fallback import local_math_answer, local_proof_review
from app.ai.retry_queue import enqueue
from app.ai.telemetry import record_request
from app.ai.tutoring import HINT_INSTRUCTION, complete_hint, local_hint
from app.core.time_utils import utcnow_naive
from app.database import SessionLocal, get_db
from app.models.agent_task_event import AgentTaskEvent
from app.models.ai_request_log import AIRequestLog
from app.models.ai_task_status import AITaskStatus
from app.models.answer_evidence import AnswerEvidence
from app.models.answer_record import AnswerRecord
from app.models.answer_review import AnswerReview
from app.models.concept import Concept
from app.models.question_sample import QuestionSample

# Re-export cohesive domain modules & schemas for backwards-compatible imports and router composition.
from app.api.ai_answers import (
    EvaluateRequest,
    FeedbackRequest,
    ReviewRequest,
    answer_evidence,
    answer_review_events,
    answer_stats,
    evaluate_answer_endpoint,
    export_answers,
    get_answer,
    list_answer_reviews,
    list_answers,
    review_answer,
    router as answers_router,
    submit_answer_feedback,
)
from app.api.ai_graph import (
    GraphCandidateBatchRequest,
    GraphCandidateUpdateRequest,
    RelatedGraphRequest,
    TextbookEvidenceReview,
    batch_save_graph_candidates,
    batch_save_preview,
    batch_validate_graph_candidates,
    build_knowledge_graph,
    cancel_graph_candidate,
    generate_ai_related_graph,
    get_graph_candidate,
    get_graph_candidate_events,
    get_related_graph,
    graph_candidate_response,
    graph_candidate_stats,
    list_graph_candidates,
    parse_ai_graph_json,
    record_candidate_event,
    restore_graph_candidate,
    review_textbook_evidence,
    router as graph_router,
    save_graph_candidate,
    textbook_evidence_subjects,
    update_graph_candidate,
    validate_graph_candidate,
    validate_graph_semantics,
    validate_graph_structure_locally,
)
from app.api.ai_ops import (
    AdminLoginRequest,
    AgentClaimRequest,
    AgentClaimRetraction,
    AgentSubgoalRequest,
    AgentSubgoalUpdateRequest,
    RetryRequest,
    admin_login,
    ai_health,
    cancel_retry_job,
    claim_payload,
    cleanup_request_logs,
    cleanup_task_statuses,
    create_claim,
    create_retry_job,
    create_subgoal,
    export_operations_dashboard,
    export_request_logs,
    failed_paths,
    get_request_log,
    list_claims,
    list_request_logs,
    list_retry_jobs,
    list_subgoals,
    list_task_statuses,
    log_request_failure,
    notify_security_alerts,
    operations_dashboard,
    prometheus_metrics,
    retract_claim,
    retry_alerts,
    retry_failed_job,
    retry_job_status,
    retry_task,
    router as ops_router,
    security_alerts,
    security_events,
    task_events,
    task_status,
    update_subgoal,
    verification_reports,
)
from app.api.ai_retrieval import (
    _SEMANTIC_CACHE_TTL,
    _SEMANTIC_RETRIEVAL_CACHE,
    format_audited_sources,
    format_graph_nodes,
    format_graph_relations,
    format_historical_problems,
    format_similar_problems,
    format_study_notes,
    get_historical_problems,
    retrieve_audited_sources,
    retrieve_study_notes,
    safe_search_similar_problems,
    safe_semantic_retrieve_concepts,
)
from app.api.ai_tools import (
    AgentPlanRequest,
    AgentResumeRequest,
    AgentRunRequest,
    AgentStepRequest,
    ExactCalculusRequest,
    ExactMathRequest,
    IdentityCheckRequest,
    LeanCheckRequest,
    SymbolicMathRequest,
    _execute_agent_run,
    agent_plan,
    agent_run,
    agent_step,
    counterexample_search,
    exact_arithmetic,
    exact_calculus,
    lean_check,
    polynomial_identity,
    record_failed_path,
    record_verification,
    resume_agent,
    router as tools_router,
    symbolic_math_tool,
    tool_capabilities,
)

router = APIRouter(
    prefix="/ai",
    tags=["AI"],
)

_answer_cache = {}
_ANSWER_CACHE_TTL = 300
_knowledge_version = 0
_cache_metrics = {"hits": 0, "misses": 0}
_stream_results = {}
_STREAM_RESULT_TTL = 600
_task_status = {}
_task_status_lock = threading.Lock()
try:
    REQUEST_BUDGET_SECONDS = max(10.0, float(os.getenv("MATH_AGENT_REQUEST_BUDGET_SECONDS", "85")))
except (TypeError, ValueError):
    REQUEST_BUDGET_SECONDS = 85.0


def remaining_generation_timeout(deadline: float, requested: float) -> float:
    """Return a provider timeout that cannot exceed the request's remaining budget."""
    remaining = deadline - time.perf_counter() - 0.5
    if remaining < 1.0:
        raise TimeoutError("本次问答已达到总时间预算。")
    return min(requested, remaining)


class RequestCancelledError(RuntimeError):
    """Raised at safe boundaries when a streaming client disconnects."""


def check_request_cancelled(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise RequestCancelledError("客户端已断开，已取消本次问答收尾。")


def set_task_status(request_id: str | None, status: str, stage: str, detail: str | None = None, db: Session | None = None, question: str = "", result: dict | None = None, record_event: bool = True):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if not request_id:
        return
    with _task_status_lock:
        _task_status[request_id] = {
            "request_id": request_id,
            "status": status,
            "stage": stage,
            "detail": detail,
            "updated_at": now.isoformat(),
        }
    if db is not None:
        if record_event:
            last_event = (
                db.query(AgentTaskEvent)
                .filter(AgentTaskEvent.request_id == request_id)
                .order_by(AgentTaskEvent.id.desc())
                .first()
            )
            if last_event is None or (last_event.status, last_event.stage, last_event.detail) != (status, stage, detail):
                db.add(AgentTaskEvent(request_id=request_id, status=status, stage=stage, detail=detail))
        item = db.query(AITaskStatus).filter(AITaskStatus.request_id == request_id).first()
        if item is None:
            item = AITaskStatus(request_id=request_id, question=question, goal=question, status=status, stage=stage, detail=detail, updated_at=now)
            db.add(item)
        else:
            item.status, item.stage, item.detail, item.updated_at = status, stage, detail, now
        if result is not None:
            item.result_json = json.dumps(result, ensure_ascii=False)
            quality = result.get("answer_quality") or {}
            item.evidence_summary = json.dumps({
                "answer_source": result.get("answer_source"),
                "quality_status": quality.get("correctness_status", "unverified"),
                "knowledge_source_count": len(result.get("knowledge_sources") or []),
            }, ensure_ascii=False)
        if status in {"succeeded", "failed", "cancelled"}:
            item.termination_reason = {
                "succeeded": (result or {}).get("stop_reason") or (result or {}).get("status") or "answer_completed",
                "failed": "execution_failed",
                "cancelled": "client_cancelled",
            }[status]
        db.commit()


def classify_ai_error(exc):
    if isinstance(exc, (APITimeoutError, TimeoutError)):
        return "timeout", "模型响应超时，请稍后重试。"
    if isinstance(exc, RateLimitError):
        return "rate_limit", "模型请求过于频繁，请稍后重试。"
    if isinstance(exc, APIConnectionError):
        return "network", "无法连接模型服务，请检查网络后重试。"
    if isinstance(exc, APIStatusError):
        code = getattr(exc, "status_code", 0)
        if code in (401, 403):
            return "auth_error", "模型 API 鉴权失败，请检查后端密钥与模型配置。"
        if code == 402:
            return "quota_exhausted", "DeepSeek 账户余额不足，请充值后重试。"
        if code == 429:
            return "rate_limit", "模型请求过于频繁，请稍后重试。"
        return ("server_error", "模型服务暂时异常，请稍后重试。") if code >= 500 else ("api_error", "模型服务返回了请求错误。")
    if isinstance(exc, (json.JSONDecodeError, ValueError)):
        return "invalid_response", "模型返回格式异常，请点击重试重新生成。"
    return "unknown", "模型暂时无法完成回答，请稍后重试。"


def cached_answer(question: str):
    now = time.monotonic()
    for key, value in list(_answer_cache.items()):
        if now - value["at"] >= _ANSWER_CACHE_TTL:
            _answer_cache.pop(key, None)
    entry = _answer_cache.get(question.casefold())
    if entry and entry["version"] == _knowledge_version and time.monotonic() - entry["at"] < _ANSWER_CACHE_TTL:
        _cache_metrics["hits"] += 1
        return entry["value"]
    _cache_metrics["misses"] += 1
    if entry:
        _answer_cache.pop(question.casefold(), None)
    return None


def invalidate_answer_cache():
    global _knowledge_version
    _knowledge_version += 1


def cleanup_stream_results():
    now = time.monotonic()
    for request_id, entry in list(_stream_results.items()):
        if now - entry["at"] >= _STREAM_RESULT_TTL:
            _stream_results.pop(request_id, None)


@router.get("/cache")
def cache_status():
    total = _cache_metrics["hits"] + _cache_metrics["misses"]
    return {"entries": len(_answer_cache), "ttl_seconds": _ANSWER_CACHE_TTL, "knowledge_version": _knowledge_version, "hits": _cache_metrics["hits"], "misses": _cache_metrics["misses"], "hit_rate": round(_cache_metrics["hits"] / total, 4) if total else None}


@router.delete("/cache")
def clear_answer_cache():
    _answer_cache.clear()
    invalidate_answer_cache()
    return {"cleared": True, "entries": 0, "knowledge_version": _knowledge_version}


@router.delete("/cache/{question}")
def invalidate_question_cache(question: str):
    removed = _answer_cache.pop(question.casefold(), None) is not None
    return {"question": question, "removed": removed}



class AskRequest(BaseModel):
    question: str
    current_question: str | None = None
    agent_mode: bool = False
    agent_parameters: dict = Field(default_factory=dict)
    teaching_mode: Literal["explain", "hint"] = "explain"
    deep_thinking: bool = False
    explain_with_model: bool = False
    include_unreviewed_drafts: bool = False
    include_study_notes: bool = True
    pinned_concept_ids: list[int] = Field(default_factory=list, max_length=20)
    pinned_chunk_ids: list[int] = Field(default_factory=list, max_length=20)
    pinned_note_ids: list[int] = Field(default_factory=list, max_length=20)


def generate_hint(request, db, request_id, cancel_event=None, progress_callback=None):
    """Hints have their own generation and persistence path, without answer repair."""
    started = time.perf_counter()
    question = (request.current_question or request.question).strip()
    set_task_status(request_id, "generating", "准备一级提示", db=db, question=question)
    if progress_callback is not None:
        progress_callback("构思启发式提示")
    check_request_cancelled(cancel_event)
    answer_source = "tutor_hint"
    try:
        answer = call_deepseek(
            messages=[{"role": "system", "content": HINT_INSTRUCTION},
                      {"role": "user", "content": request.question}],
            max_retries=1, max_tokens=600, timeout=20.0, circuit_enabled=True,
            extra_body={"thinking": {"type": "disabled"}},
            cancel_event=cancel_event,
        )
        if not complete_hint(answer):
            raise ValueError("incomplete hint")
    except RequestCancelledError:
        raise
    except Exception:
        answer, answer_source = local_hint(question), "local_hint"
    check_request_cancelled(cancel_event)
    elapsed = round(time.perf_counter() - started, 3)
    record = AnswerRecord(request_id=request_id or "unknown", question=question, answer=answer,
                          answer_source=answer_source, duration_seconds=elapsed)
    db.add(record)
    db.flush()
    result = {"request_id": request_id, "question": question, "answer": answer,
              "answer_id": record.id, "answer_source": answer_source, "teaching_mode": "hint",
              "generation_elapsed_seconds": elapsed,
              "concepts": [], "knowledge_sources": [], "agent_tool_evidence": [],
              "knowledge_graph": {"nodes": [], "relations": []}, "cache_hit": False,
              "answer_quality": {"correctness_status": "unverified"}}
    result["answer_steps"] = build_answer_links(answer, [], [], answer_source)
    db.commit()
    set_task_status(request_id, "succeeded", "一级提示已生成", db=db, question=question, result=result)
    return result



class ProofAnalyzeRequest(BaseModel):
    question: str
    proof: str
    persist_claims: bool = False
    run_lean_review: bool = False
    lean_template_id: str | None = None
    formal_statement: str | None = None
    formal_theorem_name: str | None = None
    formal_imports: str = ""
    lean_mode: Literal["auto", "lean", "natural_language"] = "auto"


@router.post("/proof-analyze")
def analyze_proof(
    request: ProofAnalyzeRequest,
    db: Session = Depends(get_db),
):
    """分析用户证明的步骤、逻辑缺口和相关知识点；可选持久化命题依赖链与 Lean 锁定签名分步审查。"""
    if not request.question.strip() or not request.proof.strip():
        raise HTTPException(status_code=422, detail="question 和 proof 不能为空。")

    matched = safe_semantic_retrieve_concepts(db, request.question, local_only=True)
    concept_context = [
        {
            "id": item["concept"].id,
            "name": item["concept"].name,
            "type": item["concept"].type,
            "similarity": item.get("similarity", 0.0),
        }
        for item in matched
    ]
    prompt = f"""
你是严格的数学证明审查助手。请分析下面的题目和用户证明。

题目：
{request.question}

用户证明：
{request.proof}

相关知识点候选：
{json.dumps(concept_context, ensure_ascii=False)}

将证明拆成有序步骤，检查每一步是否由前一步和已知条件推出。
错误类型只能使用：missing_assumption、invalid_inference、wrong_theorem、undefined_symbol、circular_reasoning、incomplete、none。
只返回 JSON：
{{
  "valid": true,
  "summary": "总体判断",
  "steps": [
    {{"step": 1, "text": "步骤内容", "status": "valid", "error_type": "none", "reason": "理由", "related_concepts": ["知识点"]}}
  ],
  "missing_assumptions": ["缺失条件"],
  "suggestions": ["改进建议"]
}}
"""
    try:
        raw = call_deepseek(
            messages=[
                {"role": "system", "content": "你是严谨的数学证明验证器，只输出合法 JSON。"},
                {"role": "user", "content": prompt},
            ],
            max_retries=1,
            retry_delay=1.0,
            response_format={"type": "json_object"},
            max_tokens=2000, timeout=25.0,
            extra_body={"thinking": {"type": "disabled"}},
        )
        result = json.loads(raw)
    except Exception as exc:
        print("[AI] proof analysis failed:", repr(exc))
        result = local_proof_review(request.question, request.proof)

    steps = result.get("steps", [])
    if not isinstance(steps, list):
        steps = []
    normalized_steps = []
    for index, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            continue
        normalized_steps.append({
            "step": step.get("step", index),
            "text": str(step.get("text", "")),
            "status": step.get("status", "invalid"),
            "error_type": step.get("error_type", "incomplete"),
            "reason": str(step.get("reason", "")),
            "related_concepts": step.get("related_concepts", []),
        })

    lean_review_result = None
    if request.run_lean_review and (request.lean_template_id or (request.formal_statement or "").strip()):
        from app.ai.lean_review import resolve_template_signature, run_locked_lean_review

        statement = (request.formal_statement or "").strip()
        thm_name = request.formal_theorem_name
        imports = request.formal_imports or ""
        if request.lean_template_id:
            tmpl = resolve_template_signature(request.lean_template_id)
            statement = statement or tmpl["formal_statement"]
            thm_name = thm_name or tmpl["theorem_name"]
            imports = imports or tmpl["imports"]
        lean_review_result = run_locked_lean_review(
            question=request.question,
            formal_statement=statement,
            proof_text=request.proof,
            theorem_name=thm_name,
            imports=imports,
            mode=request.lean_mode,
        )

    request_id = None
    claims_payload = []
    if request.persist_claims:
        from app.models.agent_claim import AgentClaim

        request_id = f"proof-{uuid4().hex[:12]}"
        set_task_status(
            request_id,
            "succeeded",
            "证明审查已完成",
            db=db,
            question=request.question,
            result={"status": "model_reviewed" if result.get("review_source") != "local_rule_fallback" else "local_rule_reviewed"},
        )
        lean_steps_by_num = {
            int(ls.get("step")): ls.get("status")
            for ls in ((lean_review_result or {}).get("steps") or [])
            if ls.get("step") is not None and ls.get("status")
        }
        prev_claim_id = None
        for idx, step in enumerate(normalized_steps, 1):
            stmt = (step.get("text") or f"步骤 {idx}").strip()[:10000]
            step_num = int(step.get("step") or idx)
            lean_tag = lean_steps_by_num.get(step_num)
            source_label = f"proof_step_{step_num} · lean:{lean_tag}" if lean_tag else f"proof_step_{step_num}"
            claim = AgentClaim(
                request_id=request_id,
                statement=stmt,
                source=source_label,
                depends_on=json.dumps([prev_claim_id] if prev_claim_id is not None else []),
                status="unverified",
            )
            db.add(claim)
            db.flush()
            prev_claim_id = claim.id
            claims_payload.append(claim_payload(claim))
        db.commit()

    response = {
        "question": request.question,
        "valid": bool(result.get("valid", False)),
        "correctness_status": "unverified",
        "review_source": result.get("review_source", "model"),
        "summary": str(result.get("summary", "")),
        "steps": normalized_steps,
        "missing_assumptions": result.get("missing_assumptions", []),
        "suggestions": result.get("suggestions", []),
        "matched_concepts": concept_context,
    }
    if request_id is not None:
        response["request_id"] = request_id
        response["claims"] = claims_payload
    if lean_review_result is not None:
        response["lean_review"] = lean_review_result
    return response


# ============================================================
# DeepSeek API helper
# ============================================================

def call_deepseek(
    messages,
    max_retries: int = 3,
    retry_delay: float = 2.0,
    response_format=None,
    max_tokens: int | None = None,
    timeout: float | None = None,
    extra_body: dict | None = None,
    on_chunk=None,
    circuit_enabled: bool = False,
    provider_client=None,
    model: str = primary_model,
    return_metadata: bool = False,
    on_reasoning=None,
    cancel_event=None,
):
    """
    调用 DeepSeek API。

    主要解决：
    - APIConnectionError
    - incomplete chunked read
    - APITimeoutError
    - RateLimitError
    - 部分 5xx 错误

    自动重试。
    """

    last_error = None
    request_started = time.perf_counter()
    first_token_at = None
    attempts = 0

    for attempt in range(max_retries):
        try:
            check_request_cancelled(cancel_event)
            if circuit_enabled:
                before_call()
            attempts = attempt + 1
            kwargs = {
                "model": model,
                "messages": messages,
            }

            if response_format is not None:
                kwargs["response_format"] = response_format

            if max_tokens is not None:
                kwargs["max_tokens"] = max_tokens

            if timeout is not None:
                kwargs["timeout"] = timeout

            if extra_body is not None:
                kwargs["extra_body"] = extra_body
            if on_chunk is not None:
                kwargs["stream"] = True

            response = (provider_client or client).chat.completions.create(**kwargs)
            if on_chunk is not None:
                text_parts = []
                for chunk in response:
                    if cancel_event is not None and cancel_event.is_set():
                        close_fn = getattr(response, "close", None)
                        if callable(close_fn):
                            try:
                                close_fn()
                            except Exception:
                                pass
                        raise RequestCancelledError("生成已取消。")
                    delta = chunk.choices[0].delta if chunk.choices and chunk.choices[0].delta else None
                    if delta is None:
                        continue
                    reasoning = getattr(delta, "reasoning_content", None)
                    if reasoning:
                        if first_token_at is None:
                            first_token_at = time.perf_counter()
                        if on_reasoning is not None:
                            on_reasoning(reasoning)
                    content = getattr(delta, "content", None)
                    if content:
                        if first_token_at is None:
                            first_token_at = time.perf_counter()
                        text_parts.append(content)
                        on_chunk(content)
                full_text = "".join(text_parts)
                if not full_text.strip():
                    raise RuntimeError("DeepSeek 流式返回了空响应。")
                record_request(True, attempts - 1, duration=time.perf_counter() - request_started, first_token=first_token_at - request_started if first_token_at else None, provider="backup" if provider_client is not None else "primary")
                circuit_success()
                return full_text

            if (
                response.choices
                and response.choices[0].message
                and response.choices[0].message.content
            ):
                record_request(True, attempts - 1, duration=time.perf_counter() - request_started, provider="backup" if provider_client is not None else "primary")
                circuit_success()
                content = response.choices[0].message.content
                if return_metadata:
                    return {
                        "content": content,
                        "diagnostics": {
                            "finish_reason": response.choices[0].finish_reason,
                            "content_length": len(content),
                            "choice_count": len(response.choices),
                            "usage": response.usage.model_dump() if response.usage else None,
                        },
                    }
                return content

            raise RuntimeError(
                "DeepSeek 返回了空响应（content_length=0，可能是 finish_reason、拒答或服务端截断）。"
            )

        except RequestCancelledError:
            raise

        except (
            APIConnectionError,
            APITimeoutError,
            RateLimitError,
        ) as exc:

            last_error = exc
            circuit_failure()

            if attempt < max_retries - 1:
                time.sleep(
                    retry_delay * (attempt + 1)
                )
                continue

            break

        except APIStatusError as exc:

            last_error = exc
            circuit_failure()

            # 只有服务器错误才值得重试
            if exc.status_code >= 500:
                if attempt < max_retries - 1:
                    time.sleep(
                        retry_delay * (attempt + 1)
                    )
                    continue

            break

        except Exception as exc:

            last_error = exc
            circuit_failure()

            # 未知错误不无限重试
            break

    if last_error is not None:
        record_request(False, max(attempts - 1, 0), repr(last_error), duration=time.perf_counter() - request_started, provider="backup" if provider_client is not None else "primary")
        raise last_error

    raise RuntimeError(
        "DeepSeek API 调用失败。"
    )



def _ask_impl(
    request: AskRequest,
    db: Session = Depends(get_db),
    stream_callback=None,
    request_id: str | None = None,
    cancel_event=None,
    progress_callback=None,
    reasoning_callback=None,
):
    started_at = time.perf_counter()
    effective_budget = max(REQUEST_BUDGET_SECONDS, thinking_timeout + 15.0) if request.deep_thinking else REQUEST_BUDGET_SECONDS
    deadline = started_at + effective_budget
    degradation = []
    agent_tool_evidence = []
    question = request.question.strip()
    user_question = (request.current_question or question).strip()
    is_conversation = bool(request.current_question)
    def emit_progress(stage: str):
        if progress_callback is not None:
            progress_callback(stage)
    set_task_status(request_id, "queued", "准备问答", db=db, question=user_question)
    check_request_cancelled(cancel_event)

    if not question:
        raise HTTPException(
            status_code=400,
            detail="问题不能为空。"
        )

    if request.teaching_mode == "hint":
        return generate_hint(request, db, request_id, cancel_event, progress_callback=progress_callback)

    db.add(QuestionSample(question_hash=hashlib.sha256(user_question.encode("utf-8")).hexdigest(), question_length=len(user_question), source="ask"))
    db.commit()

    has_custom_context = bool(
        request.include_unreviewed_drafts
        or request.pinned_concept_ids
        or request.pinned_chunk_ids
        or request.pinned_note_ids
    )
    cache_key = question if not request.deep_thinking else f"think::{question}"
    cached = None if (request.agent_mode or has_custom_context) else cached_answer(cache_key)
    if cached is not None:
        cached = dict(cached)
        cached["request_id"] = request_id
        cached["cache_hit"] = True
        set_task_status(request_id, "succeeded", "缓存命中", db=db, question=user_question, result=cached, record_event=False)
        return cached

    # ========================================================
    # 1. 语义检索知识点
    # ========================================================

    emit_progress("检索相关知识点")
    explicit_tool_plan = plan_next_action(user_question, evidence=[], iterations=0, parameters=request.agent_parameters) if request.agent_mode else None
    local_retrieval_only = explicit_tool_plan is not None and explicit_tool_plan["action"] in {"exact_arithmetic", "exact_calculus", "symbolic_math", "polynomial_identity", "lean_check"}
    matched_concepts = (
        safe_semantic_retrieve_concepts(
            db,
            user_question,
            **({"local_only": True} if local_retrieval_only else {}),
        )
    )
    if request.pinned_concept_ids:
        existing_cids = {item["concept"].id for item in matched_concepts if item.get("concept")}
        pinned_rows = db.query(Concept).filter(Concept.id.in_(request.pinned_concept_ids)).all()
        by_cid = {c.id: c for c in pinned_rows}
        pinned_items = [
            {"concept": by_cid[cid], "similarity": 1.0, "reason": "已钉选至本轮上下文"}
            for cid in request.pinned_concept_ids
            if cid in by_cid and cid not in existing_cids
        ]
        matched_concepts = pinned_items + matched_concepts
    audited_sources = retrieve_audited_sources(
        db,
        user_question,
        matched_concepts,
        limit=8,
        include_unreviewed=bool(request.include_unreviewed_drafts),
        pinned_chunk_ids=request.pinned_chunk_ids or None,
    )
    study_notes_context = (
        retrieve_study_notes(
            db,
            user_question,
            matched_concepts,
            pinned_note_ids=request.pinned_note_ids or None,
            limit=4,
        )
        if request.include_study_notes or request.pinned_note_ids
        else []
    )
    set_task_status(request_id, "retrieving", "检索知识点", db=db, question=user_question)
    check_request_cancelled(cancel_event)
    print("[Timing] concept retrieval: %.2fs" % (time.perf_counter() - started_at))

    if request.agent_mode:
        emit_progress("执行受控精确计算")
        plan = plan_next_action(user_question, evidence=[{"status": "source_available"}] if audited_sources else [], iterations=0, parameters=request.agent_parameters)
        action = plan["action"]
        params = dict(plan.get("parameters") or {})
        params.update(request.agent_parameters or {})
        if action == "exact_calculus":
            params["operation"] = plan["parameters"]["operation"]
        try:
            if action == "exact_arithmetic" and params.get("expression"):
                agent_tool_evidence.append(evaluate_exact(str(params["expression"])))
            elif action == "exact_calculus":
                if params.get("operation") == "differentiate":
                    agent_tool_evidence.append(differentiate_polynomial(str(params.get("expression", "")), variable=str(params.get("variable", "x"))))
                elif params.get("operation") == "integrate_definite":
                    agent_tool_evidence.append(integrate_polynomial_definite(str(params.get("expression", "")), params.get("lower"), params.get("upper"), variable=str(params.get("variable", "x"))))
                else:
                    raise ExactMathError("微积分操作参数无效。")
            elif action == "symbolic_math":
                try:
                    agent_tool_evidence.append(execute_symbolic_math_safe(str(params.get("operation", "")), params))
                except SymbolicTimeoutError as exc:
                    agent_tool_evidence.append({"status": "tool_timeout", "planned_action": action, "detail": str(exc)})
            elif action == "polynomial_identity":
                agent_tool_evidence.append(verify_polynomial_identity(str(params.get("left", "")), str(params.get("right", ""))))
            elif action == "counterexample_search" and params.get("left") and params.get("right"):
                bounds = params.get("range", [-10, 10])
                agent_tool_evidence.append(check_identity(str(params["left"]), str(params["right"]), start=int(bounds[0]), end=int(bounds[1])))
            elif action == "lean_check" and params.get("theorem"):
                agent_tool_evidence.append(check_known_theorem(str(params["theorem"])))
            elif action == "request_clarification":
                agent_tool_evidence.append({"status": "needs_clarification", "planned_action": action, "missing_parameters": params.get("missing", []), "detail": plan.get("reason", "请补充题目条件。")})
            else:
                agent_tool_evidence.append({"status": "needs_clarification", "planned_action": action, "missing_parameters": sorted(set({"exact_arithmetic": ["expression"], "counterexample_search": ["left", "right"], "lean_check": ["theorem"]}.get(action, [])) - set(params))})
        except ExactMathError as exc:
            agent_tool_evidence.append({"status": "tool_error", "planned_action": action, "detail": str(exc)})
        for tool_result in agent_tool_evidence:
            if tool_result.get("status") == "tool_error":
                record_failed_path(db, request_id or "unknown", action, "tool_error", tool_result.get("detail"))
            elif tool_result.get("evidence_type"):
                record_verification(db, request_id or "unknown", tool_result)
        set_task_status(request_id, "tool_completed", f"Agent 预检：{action}", db=db, question=user_question, result={"agent_tool_evidence": agent_tool_evidence})

    concept_ids = [
        item["concept"].id
        for item in matched_concepts
    ]

    # ========================================================
    # 2. 历史题目召回
    # ========================================================

    historical_problems = (
        get_historical_problems(
            db=db,
            matched_concepts=matched_concepts,
            limit=10
        )
    )
    set_task_status(request_id, "retrieving", "召回历史题目", db=db, question=user_question)
    check_request_cancelled(cancel_event)
    print("[Timing] historical retrieval: %.2fs" % (time.perf_counter() - started_at))

    # ========================================================
    # 3. 历史相似题目
    # ========================================================

    similar_problems = (
        safe_search_similar_problems(
            db=db,
            question=user_question,
            concept_ids=concept_ids
        )
    )
    set_task_status(request_id, "retrieving", "检索相似题目", db=db, question=user_question)
    check_request_cancelled(cancel_event)
    print("[Timing] similar problems: %.2fs" % (time.perf_counter() - started_at))

    # ========================================================
    # 4. 构建知识图谱
    # ========================================================

    emit_progress("整理上下文与知识图谱")
    (
        graph_nodes,
        graph_relations
    ) = build_knowledge_graph(
        db,
        matched_concepts
    )
    set_task_status(request_id, "generating", "构建知识图谱", db=db, question=user_question)
    check_request_cancelled(cancel_event)
    print("[Timing] graph build: %.2fs" % (time.perf_counter() - started_at))

    # ========================================================
    # 5. 格式化 Prompt 数据
    # ========================================================

    graph_text = format_graph_nodes(
        graph_nodes
    )

    relation_text = format_graph_relations(
        graph_relations
    )

    historical_problem_text = (
        format_historical_problems(
            historical_problems
        )
    )

    similar_problem_text = (
        format_similar_problems(
            similar_problems
        )
    )

    # ========================================================
    # 6. 最终数学回答 Prompt
    # ========================================================

    prompt = f"""
你是一名专业的数学知识助手。

你的任务是回答用户提出的数学问题。

============================================================
用户问题
============================================================

{question}

============================================================
受控工具预检证据（仅在 agent_mode 开启时存在）
============================================================

{json.dumps(agent_tool_evidence, ensure_ascii=False) if agent_tool_evidence else "无。不要声称执行过外部计算。"}

============================================================
一、当前问题相关知识点
============================================================

{graph_text}

============================================================
二、知识点之间的关系
============================================================

{relation_text}

============================================================
三、历史题目与已有解答
============================================================

{historical_problem_text}

============================================================
四、历史相似题目
============================================================

{similar_problem_text}

============================================================
回答要求
============================================================

1. 首先直接回答用户的问题。

2. 如果用户要求证明，
   必须给出完整、严谨的数学证明。

3. 可以参考历史题目和已有解答，
   但必须根据当前问题重新进行数学推导。

4. 不要机械复制历史题目的答案。

5. 历史解答只是参考资料。
   如果历史解答存在错误、不完整或不严谨，
   必须根据严格的数学推理进行修正。

6. 如果历史题目与当前问题高度相似，
   可以借鉴其证明思路，
   但必须根据当前问题重新组织答案。

7. 不要声称自己做过不存在的历史题目。

8. 不要创造数据库中不存在的历史题目、
   历史解答或知识点。

9. 如果使用知识图谱中的定理、性质或方法，
   可以自然地解释它们在当前问题中的作用。

10. 数学证明应优先使用定义、定理和严格的逻辑推导。

11. 对于拓扑学问题，
    特别注意区分：

    - 集合
    - 拓扑空间
    - 映射
    - 像
    - 原像
    - 开集
    - 开覆盖
    - 有限子覆盖
    - 紧性
    - 紧集

12. 不要为了使用知识图谱而强行加入无关知识。

13. 如果当前问题和历史题目高度相似，
    可以指出两者之间的联系，
    但不要虚构用户曾经做过某道题。

14. 回答应当具有数学教材级别的严谨性，
    同时尽量让学生能够理解证明为什么成立。

15. 如果问题存在数学上的歧义，
    应先说明采用的定义或解释。

16. 历史题目和相似题目只是辅助材料，
    不能把它们当作数学事实。

17. 如果知识图谱中的关系与严格数学推理冲突，
    以严格数学推理为准。

18. 如果当前问题可以由某个定理直接解决，
    应明确指出所使用的定理。

19. 如果给出证明，
    应尽量按照：

    定义
    → 已知条件
    → 关键定理
    → 推导
    → 结论

    的结构组织。

20. 不要输出与问题无关的大段知识背景。

请直接用中文回答。
"""

    # 最终回答按动态预算带入高价值上下文，兼顾充分推理与延迟控制。
    notes_block = format_study_notes(study_notes_context)
    notes_section = f"\n\n个人学习笔记参考（仅供参考）：\n{notes_block}" if notes_block else ""
    source_section_title = "参考教材片段（标注‘未校对草稿’的片段可能有 OCR 错字；没有片段时不要虚构出处）：" if request.include_unreviewed_drafts or any(s.get("pinned") for s in audited_sources) else "经过审核的教材片段（只能引用这些片段；没有片段时不要虚构出处）："
    compact_prompt = f"""请用中文回答这个数学问题：

{user_question}

相关知识点：
{format_graph_nodes(graph_nodes[:12])}

{source_section_title}
{format_audited_sources(audited_sources)}

关键关系：
{format_graph_relations(graph_relations[:20])}

可参考历史题：
{format_historical_problems(historical_problems, max_items=4, max_content_length=550, max_solution_length=800)}{notes_section}

要求：先给结论；证明题按“定义—关键依据—推导—结论”写出清晰严谨的证明；公式请用 \\( ... \\) 与 \\[ ... \\]。"""

    direct_math_prompt = f"""请完整而清晰地回答数学问题：{user_question}

如果这是一个定理或概念，请依次给出：
1. 准确的定义或定理陈述；
2. 所需条件；
3. 结论及关键公式（使用 \\( ... \\) 与 \\[ ... \\]）；
4. 严谨证明思路或一个典型应用。

请直接给出数学内容，不要提及知识库、系统或无法回答。"""

    if is_conversation:
        context_sections = []
        if graph_nodes:
            context_sections.append(f"相关知识点：\n{format_graph_nodes(graph_nodes[:12])}")
        if audited_sources:
            context_sections.append(f"{source_section_title}\n{format_audited_sources(audited_sources)}")
        if graph_relations:
            context_sections.append(f"关键关系：\n{format_graph_relations(graph_relations[:20])}")
        if historical_problems:
            context_sections.append(f"可参考历史题：\n{format_historical_problems(historical_problems, max_items=4, max_content_length=550, max_solution_length=800)}")
        if notes_block:
            context_sections.append(f"个人学习笔记参考（仅供参考，不视作已验证定理）：\n{notes_block}")
        kb_block = ("\n\n【本地参考资料（仅在相关时使用，不得编造）】\n" + "\n\n".join(context_sections)) if context_sections else ""
        primary_prompt = f"{question}{kb_block}\n\n格式要求：行内公式用 \\( ... \\)，独立公式用 \\[ ... \\]。"
    else:
        primary_prompt = compact_prompt if (matched_concepts or notes_block) else direct_math_prompt
        if not matched_concepts and not notes_block and audited_sources:
            primary_prompt += f"\n{source_section_title}\n" + format_audited_sources(audited_sources)
    primary_prompt += ("\n\n教材引用规则：只有确实使用提供的片段时，才在对应推理段落末尾写 [S片段编号]，例如 [S12]。"
                       "不得引用未提供的编号；引用只说明资料来源，不等于该推理已被验证。")
    active_model = thinking_model if request.deep_thinking else primary_model
    primary_timeout = thinking_timeout if request.deep_thinking else (30.0 if matched_concepts else 60.0)
    primary_max_tokens = 4096 if request.deep_thinking else 2400
    model_extra_body = None if request.deep_thinking else {"thinking": {"type": "disabled"}}

    # ========================================================
    # 7. 最终 DeepSeek 调用
    # ========================================================

    # A polynomial identity has a deterministic final answer. Do not expose
    # provisional model tokens that may contradict that result before the guard.
    deterministic_identity = any(item.get("evidence_type") == "polynomial_identity" for item in agent_tool_evidence)
    calculus_evidence = next((item for item in agent_tool_evidence if item.get("evidence_type") in {"symbolic_derivative", "exact_definite_integral"}), None)
    symbolic_evidence = next((item for item in agent_tool_evidence if item.get("evidence_type") == "symbolic_math" and item.get("status") == "computed"), None)
    symbolic_guided_mode = symbolic_evidence is not None and (bool(request.explain_with_model) or wants_step_derivation(user_question))
    tool_boundary = next((item for item in agent_tool_evidence if (item.get("status") == "tool_error" and item.get("planned_action") in {"exact_calculus", "symbolic_math", "polynomial_identity"}) or (item.get("status") == "needs_clarification" and item.get("planned_action") == "request_clarification")), None)
    deterministic_tool_answer = deterministic_identity or calculus_evidence is not None or (symbolic_evidence is not None and not symbolic_guided_mode) or tool_boundary is not None
    if deterministic_tool_answer:
        stream_callback = None
    answer_source = "exact_tool" if deterministic_tool_answer else ("symbolic_math_guided" if symbolic_guided_mode else "deepseek")
    reasoning_parts: list[str] = []
    def on_reasoning_chunk(text: str):
        reasoning_parts.append(text)
        if reasoning_callback is not None:
            reasoning_callback(text)
    try:
        if symbolic_guided_mode:
            emit_progress("SymPy 已验算，正在展开分步推导")
            locked_summary = format_symbolic_answer(symbolic_evidence)
            guided_prompt = (
                f"用户问题：{user_question}\n\n"
                "【已由受控 SymPy 符号引擎精确计算并核验的锁定结论（严禁篡改）】\n"
                f"{locked_summary}\n\n"
                "请严格围绕上述已验证结论，分步骤写出清晰、完整的教学推导过程：\n"
                "1. 列出关键方法、公式或定理条件；\n"
                "2. 给出逐步演算过程，每一步与已验证结论保持严格一致；\n"
                "3. 简明补充几何直观、适用范围或常见易错点。\n"
                "公式使用 \\( ... \\) 或 \\[ ... \\]，不要编造与锁定结果冲突的数值。"
            )
            answer = call_deepseek(
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "你是一名严谨的中文数学导师。当系统提供 SymPy 已验证结论时，"
                            "你必须锁定该结论作为最终答案，只负责展开清晰严谨的分步推导与直观解释，严禁篡改最终计算结果。"
                        ),
                    },
                    {"role": "user", "content": guided_prompt},
                ],
                max_retries=1,
                max_tokens=primary_max_tokens,
                timeout=remaining_generation_timeout(deadline, primary_timeout),
                on_chunk=stream_callback,
                on_reasoning=on_reasoning_chunk if request.deep_thinking else None,
                cancel_event=cancel_event,
                circuit_enabled=True,
                model=active_model,
                extra_body=model_extra_body,
            )
            answer_source = "symbolic_math_guided"
            print("[Timing] symbolic-guided final answer: %.2fs" % (time.perf_counter() - started_at))
        else:
            if not deterministic_tool_answer:
                emit_progress("深度思考推导中" if request.deep_thinking else "等待 DeepSeek 响应")

            answer = "" if deterministic_tool_answer else call_deepseek(
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "你是一名专业、严谨的数学知识助手，"
                            "擅长数学证明、数学知识图谱、"
                            "历史题目检索和数学题目分析。"
                        )
                    },
                    {
                        "role": "user",
                        "content": primary_prompt
                    }
                ],
                max_retries=1,
                max_tokens=primary_max_tokens,
                timeout=remaining_generation_timeout(deadline, primary_timeout),
                on_chunk=stream_callback,
                on_reasoning=on_reasoning_chunk if request.deep_thinking else None,
                cancel_event=cancel_event,
                circuit_enabled=True,
                model=active_model,
                extra_body=model_extra_body,
            )
            print("[Timing] final answer: %.2fs" % (time.perf_counter() - started_at))

    except RequestCancelledError:
        raise

    except Exception as exc:

        print(
            "[AI] final answer generation failed:",
            repr(exc)
        )
        if symbolic_guided_mode and symbolic_evidence is not None:
            # Never lose a verified SymPy answer if the model call fails.
            degradation.append("symbolic_guided_fallback")
            answer = format_symbolic_answer(symbolic_evidence)
            answer_source = "symbolic_math_tool"
            set_task_status(request_id, "degraded", "分步讲解模型暂不可用，已返回 SymPy 精确验算结果", repr(exc), db=db, question=user_question)
        else:
            degradation.append("primary_failed")
            set_task_status(request_id, "degraded", "主模型失败，执行降级", repr(exc), db=db, question=user_question)

            # 若配置了备用 OpenAI 兼容服务，先切换供应商，避免再次消耗主服务超时。
            if backup_client is not None:
                try:
                    answer = call_deepseek(
                        messages=[{"role": "system", "content": "你是一名严谨的中文数学教师，直接给出可靠答案。"}, {"role": "user", "content": user_question}],
                        max_retries=1, max_tokens=primary_max_tokens, timeout=remaining_generation_timeout(deadline, 30.0),
                        on_chunk=stream_callback,
                        cancel_event=cancel_event,
                        extra_body={"thinking": {"type": "disabled"}} if stream_callback else None,
                        provider_client=backup_client, model=backup_model,
                    )
                    answer_source = "backup_model"
                    degradation.append("backup_model")
                    set_task_status(request_id, "generating", "备用模型生成", db=db, question=user_question)
                    print("[AI] backup model answered")
                except RequestCancelledError:
                    raise
                except Exception as backup_exc:
                    print("[AI] backup model failed:", repr(backup_exc))
                    answer = None
            else:
                answer = None

            # 第一轮使用图谱上下文；若模型返回空内容或超时，改用更长时限的
            # 纯数学回答请求，避免无关的知识库兜底替代真正答案。
            if not answer:
              try:
                answer = call_deepseek(
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "你是一名严谨的中文数学教师。直接回答问题；"
                                "若问题是定理，给出定理陈述、条件和证明思路或完整证明。"
                            ),
                        },
                        {
                            "role": "user",
                            "content": (
                                f"请认真回答以下数学问题，不要提及知识库或系统状态：\n\n{user_question}"
                            ),
                        },
                    ],
                    max_retries=1,
                    max_tokens=1800,
                    timeout=remaining_generation_timeout(deadline, 60.0),
                    on_chunk=stream_callback,
                    cancel_event=cancel_event,
                    circuit_enabled=True,
                    extra_body={"thinking": {"type": "disabled"}},
                )
                answer_source = "deepseek_extended"
                degradation.append("extended_primary")
                set_task_status(request_id, "generating", "延长生成", db=db, question=user_question)
                print("[Timing] extended answer: %.2fs" % (time.perf_counter() - started_at))
              except RequestCancelledError:
                raise
              except Exception as retry_exc:
                print("[AI] extended answer generation failed:", repr(retry_exc))
                answer = local_math_answer(user_question, db)
                answer_source = "local_fallback"
                degradation.append("local_fallback")
                set_task_status(request_id, "degraded", "本地数学兜底", db=db, question=user_question)
                print("[AI] using deterministic local fallback")

    # ========================================================
    # 8. 返回完整结果
    # ========================================================

    # 非流式请求允许在展示前做一次质量修复；流式响应已经发送过 token，不能重复推送。
    answer, formula_fixes = repair_formula(answer)
    check_request_cancelled(cancel_event)
    initial_quality = evaluate_answer(answer, user_question)
    if stream_callback is None and answer_source in {"deepseek", "deepseek_extended", "backup_model"} and initial_quality["score"] < 0.5:
        try:
            repaired = call_deepseek(
                messages=[
                    {"role": "system", "content": "你是严谨的中文数学教师。必须写出结论、全部条件、关键推导和最终结论；不要讨论系统状态。"},
                    {"role": "user", "content": f"请修正并完整回答：{user_question}\n{quality_retry_instruction(initial_quality)}\n\n原回答：{answer}"},
                ],
                max_retries=1, max_tokens=1800, timeout=remaining_generation_timeout(deadline, 60.0), cancel_event=cancel_event, circuit_enabled=True, extra_body={"thinking": {"type": "disabled"}},
            )
            repaired_quality = evaluate_answer(repaired, user_question)
            if repaired_quality["score"] >= initial_quality["score"]:
                answer, answer_source = repaired, "quality_retry"
                print("[AI] quality retry improved answer")
        except RequestCancelledError:
            raise
        except Exception as quality_exc:
            print("[AI] quality retry skipped:", repr(quality_exc))

    model_answer_before_tool_guard = None
    if tool_boundary is not None:
        if tool_boundary["status"] == "needs_clarification":
            labels = {"expression": "计算表达式", "lower": "积分下限", "upper": "积分上限", "left": "等式左侧", "right": "等式右侧"}
            missing = "、".join(labels.get(key, key) for key in tool_boundary.get("missing_parameters", []))
            answer = f"需要补充条件：{missing or '题目目标或必要条件'}。\n{tool_boundary.get('detail', '')}\n尚未执行成功计算，不能给出已验证结论。"
        else:
            answer = f"当前受控工具无法处理此输入：{tool_boundary.get('detail', '')}\n这表示工具范围不足，不代表该数学问题无解。本轮没有成功验证证据；可以调整输入或改用其他已配置工具。"
        answer_source = "tool_boundary"
    if calculus_evidence is not None:
        item = calculus_evidence
        if item["evidence_type"] == "symbolic_derivative":
            answer = f"结论：对 \\({polynomial_latex(item['expression'])}\\) 求导，导函数为 \\({polynomial_latex(item['derivative'])}\\)。\n依据：对多项式逐项使用幂函数求导法则，系数按有理数精确计算。"
        else:
            answer = (f"结论：\\({item['expression_latex']}\\) 在 [{item['lower']}, {item['upper']}] 上的定积分为 {item['value']}。\n"
                      f"原函数：\\({item['antiderivative_latex']}\\)。\n依据：逐项积分后计算 F(上限) - F(下限)，全程使用精确有理数运算。")
        answer += f"\n适用范围：{item['assumptions']}"
        answer_source = "exact_calculus_tool"
        answer, formula_fixes = repair_formula(answer)
    if symbolic_evidence is not None and not symbolic_guided_mode:
        answer = format_symbolic_answer(symbolic_evidence)
        answer_source = "symbolic_math_tool"
        answer, formula_fixes = repair_formula(answer)
    identity_evidence = next((item for item in agent_tool_evidence if item.get("evidence_type") == "polynomial_identity"), None)
    if identity_evidence is not None:
        model_answer_before_tool_guard = answer or None
        conclusion = "恒等式成立" if identity_evidence["identity"] else "不是恒等式"
        answer = (f"结论：{conclusion}。\n\n"
                  f"比较对象：{identity_evidence['left']} 与 {identity_evidence['right']}。\n"
                  f"将左侧减去右侧，精确整理得到：{identity_evidence['difference']}。\n"
                  "依据：比较全部有理数系数，不是有限点代入。\n"
                  f"适用范围：{identity_evidence['assumptions']}")
        answer_source = "polynomial_identity_tool"
        answer, formula_fixes = repair_formula(answer)
    print("[Timing] request=%s total ask: %.2fs" % (request_id, time.perf_counter() - started_at))
    result = {
        "request_id": request_id,
        "question": user_question,

        "answer": answer,
        "answer_source": answer_source,
        "reasoning_content": "".join(reasoning_parts).strip() or None,
        "deep_thinking": bool(request.deep_thinking),
        "model_answer_before_tool_guard": model_answer_before_tool_guard,
        "answer_quality": evaluate_answer(answer, user_question),
        "formula_fixes": formula_fixes,
        "generation_budget_seconds": REQUEST_BUDGET_SECONDS,
        "generation_elapsed_seconds": round(time.perf_counter() - started_at, 3),
        "degradation": degradation,
        "knowledge_sources": audited_sources,
        "study_notes_used": study_notes_context,
        "context_used": {
            "concept_count": len(matched_concepts),
            "source_count": len(audited_sources),
            "note_count": len(study_notes_context),
            "unreviewed_included": any(
                s.get("review_status") != "approved" or s.get("document_review_status") != "approved"
                for s in audited_sources
            ),
            "prompt_chars": len(primary_prompt),
            "pinned_concept_ids": list(request.pinned_concept_ids),
            "pinned_chunk_ids": list(request.pinned_chunk_ids),
            "pinned_note_ids": list(request.pinned_note_ids),
        },
        "agent_tool_evidence": agent_tool_evidence,

        "concepts": [
            {
                "id": item["concept"].id,
                "name": item["concept"].name,
                "type": item["concept"].type,
                "similarity": item.get("similarity"),
                "reason": item.get("reason", "")
            }
            for item in matched_concepts
        ],

        "historical_problems": [
            {
                "id": problem["id"],
                "title": problem["title"],
                "content": problem["content"],
                "solution": problem["solution"],
                "difficulty": problem["difficulty"],
                "importance": problem["importance"],
                "matched_concepts": (
                    problem["matched_concepts"]
                ),
                "score": problem.get("score", 0.0),
                "coverage": problem.get("coverage", 0.0)
            }
            for problem in historical_problems
        ],

        "similar_problems": similar_problems,

        "knowledge_graph": {
            "nodes": graph_nodes,
            "relations": graph_relations
        }
    }
    result["cache_hit"] = False
    result["answer_steps"] = build_answer_links(answer, audited_sources, agent_tool_evidence, answer_source)
    _answer_cache[cache_key.casefold()] = {"at": time.monotonic(), "version": _knowledge_version, "value": result}
    quality = result["answer_quality"]
    if not is_conversation and quality.get("score", 1.0) < 0.75 and not (request_id or "").startswith("retry-"):
        result["quality_retry_job"] = enqueue("answer", user_question, max_attempts=2, priority=5)
    answer_record = AnswerRecord(request_id=request_id or "unknown", question=user_question, answer=answer,
                                 answer_source=answer_source, quality_score=quality.get("score"),
                                 duration_seconds=round(time.perf_counter() - started_at, 3))
    db.add(answer_record)
    check_request_cancelled(cancel_event)
    db.flush()
    db.add(AnswerEvidence(answer_id=answer_record.id, evidence_type="step_links", status="mapped",
                          subject="逐步引用与工具范围", method="explicit_citations_and_scoped_tools",
                          assumptions="引用不等于推理正确；工具只覆盖它实际计算的对象。",
                          details=json.dumps(result["answer_steps"], ensure_ascii=False)))
    for tool_result in agent_tool_evidence:
        db.add(AnswerEvidence(
            answer_id=answer_record.id,
            evidence_type=str(tool_result.get("evidence_type") or tool_result.get("planned_action") or "agent_tool"),
            status=str(tool_result.get("status", "unverified")),
            subject=str(tool_result.get("expression") or tool_result.get("theorem") or tool_result.get("left") or "受控工具结果"),
            method=str(tool_result.get("method") or tool_result.get("planned_action") or "controlled_agent"),
            assumptions=tool_result.get("assumptions"),
            details=json.dumps(tool_result, ensure_ascii=False),
        ))
    db.add(AnswerEvidence(
        answer_id=answer_record.id,
        evidence_type="structural_quality",
        status="unverified",
        subject="回答的条件、推理、结论和公式结构",
        method="heuristic_answer_quality",
        assumptions="结构信号不能证明数学结论正确。",
        details=json.dumps(result["answer_quality"], ensure_ascii=False),
    ))
    if audited_sources:
        db.add(AnswerEvidence(
            answer_id=answer_record.id,
            evidence_type="knowledge_source",
            status="source_available",
            subject="回答使用的教材片段",
            method="reviewed_local_knowledge",
            assumptions="来源片段支持相关背景，不自动证明当前回答的全部推理。",
            details=json.dumps(audited_sources, ensure_ascii=False),
        ))
    if (quality.get("score") or 0.0) < 0.5:
        db.add(AnswerReview(answer_id=answer_record.id, note="自动质量评估为低质量，建议人工核对。"))
    db.add(AIRequestLog(request_id=request_id or "unknown", question=user_question, status="succeeded", duration_seconds=round(time.perf_counter() - started_at, 3)))
    db.commit()
    db.refresh(answer_record)
    result["answer_id"] = answer_record.id
    set_task_status(request_id, "succeeded", "回答完成", db=db, question=user_question, result=result)
    return result


@router.post("/ask")
def ask(request: AskRequest, db: Session = Depends(get_db)):
    request_id = uuid4().hex[:12]
    started_at = time.perf_counter()
    try:
        return _ask_impl(request, db, request_id=request_id)
    except Exception as exc:
        set_task_status(request_id, "failed", "问答失败", str(exc))
        log_request_failure(db, request_id, request.question.strip(), started_at, exc)
        raise


@router.post("/ask-stream")
async def ask_stream(request: AskRequest, request_id: str | None = None):
    """以 SSE 发送阶段进度，最后发送与 /ask 相同的完整结果。"""
    async def events():
        trace_id = request_id or uuid4().hex[:12]
        started_at = time.perf_counter()
        sequence = 0
        def emit(event, payload):
            nonlocal sequence
            sequence += 1
            return f"id: {sequence}\nevent: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        cleanup_stream_results()
        if request_id and request_id in _stream_results:
            yield emit("result", _stream_results[request_id]["value"])
            return
        yield emit("progress", {"stage": "检索知识点"})
        chunks = queue.Queue()
        cancel_event = threading.Event()
        task = None
        try:
            db = SessionLocal()
            task = asyncio.create_task(asyncio.to_thread(_ask_impl, request, db, stream_callback=chunks.put, request_id=trace_id, cancel_event=cancel_event))
            yield emit("progress", {"stage": "召回历史题目"})
            yield emit("progress", {"stage": "生成数学解答"})
            while not task.done():
                while not chunks.empty():
                    yield emit("token", {"text": chunks.get_nowait()})
                await asyncio.sleep(0.1)
            while not chunks.empty():
                yield emit("token", {"text": chunks.get_nowait()})
            result = await task
            if not result.get("answer", "").strip():
                result = await asyncio.to_thread(_ask_impl, request, db)
            if request_id:
                _stream_results[request_id] = {"at": time.monotonic(), "value": result}
            yield emit("result", result)
        except Exception as exc:
            if isinstance(exc, RequestCancelledError):
                set_task_status(trace_id, "cancelled", "客户端已断开", str(exc), db=db if 'db' in locals() else None, question=request.question.strip())
            else:
                set_task_status(trace_id, "failed", "问答失败", str(exc), db=db if 'db' in locals() else None, question=request.question.strip())
            if isinstance(exc, HTTPException):
                code, detail = "http_error", str(exc.detail)
            else:
                code, detail = classify_ai_error(exc)
            if 'db' in locals():
                log_request_failure(db, trace_id, request.question.strip(), started_at, exc)
            yield emit("error", {"error_code": code, "detail": detail})
        finally:
            cancel_event.set()
            if task is None or task.done():
                if 'db' in locals():
                    db.close()
            elif 'db' in locals():
                async def close_after_task():
                    try:
                        await asyncio.shield(task)
                    except BaseException:
                        pass
                    finally:
                        db.close()
                asyncio.create_task(close_after_task())
    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


router.include_router(ops_router)
router.include_router(answers_router)
router.include_router(tools_router)
router.include_router(graph_router)
