from __future__ import annotations

import json
import asyncio
import queue
import csv
import io
import hashlib
import re
import os
import hmac
import urllib.request
from uuid import uuid4
import time
import threading
from datetime import datetime, timedelta, timezone
from typing import Literal
from app.ai.tutoring import HINT_INSTRUCTION, local_hint, complete_hint
from app.ai.answer_links import build_answer_links

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import func, or_, and_

from openai import (
    APIConnectionError,
    APITimeoutError,
    RateLimitError,
    APIStatusError,
)

from app.database import SessionLocal
from app.models.concept import Concept
from app.models.concept_relation import ConceptRelation
from app.models.problem import Problem
from app.models.problem_concept import ProblemConcept
from app.models.graph_candidate import GraphCandidate
from app.models.concept_alias import ConceptAlias
from app.models.graph_candidate_event import GraphCandidateEvent
from app.models.graph_evidence import GraphEvidence
from app.models.ai_retry_job import AIRetryJob
from app.models.ai_request_log import AIRequestLog
from app.models.question_sample import QuestionSample
from app.models.answer_record import AnswerRecord, AnswerFeedback
from app.models.answer_evidence import AnswerEvidence
from app.models.agent_task_event import AgentTaskEvent
from app.models.agent_subgoal import AgentSubgoal
from app.models.agent_verification_report import AgentVerificationReport
from app.models.agent_failed_path import AgentFailedPath
from app.models.answer_review import AnswerReview
from app.models.answer_review_event import AnswerReviewEvent
from app.models.security_event import SecurityEvent
from app.models.ai_task_status import AITaskStatus
from app.models.conversation import ConversationMessage
from app.models.knowledge_source import KnowledgeDocument, KnowledgeChunk

from app.ai.analyzer import client, backup_client, backup_model, primary_api_key, primary_base_url, primary_model, primary_timeout
from app.ai.concept_matcher import (
    semantic_retrieve_concepts,
    search_similar_problems,
    normalize_relation,
    find_concept_by_name_or_alias,
    RELATION_PRIORITY,
)
from app.ai.telemetry import record_request, snapshot
from app.ai.retry_queue import enqueue, get_job, queue_stats, cancel_job
from app.ai.local_fallback import local_math_answer, local_proof_review
from app.ai.answer_quality import evaluate_answer, quality_retry_instruction
from app.ai.formula_validator import repair_formula
from app.ai.circuit_breaker import before_call, success as circuit_success, failure as circuit_failure, snapshot as circuit_snapshot
from app.ai.exact_math import ExactMathError, check_identity, evaluate_exact
from app.ai.exact_calculus import differentiate_polynomial, integrate_polynomial_definite, verify_polynomial_identity, polynomial_latex
from app.ai.agent_controller import plan_next_action, extract_calculus_request
from app.models.agent_claim import AgentClaim
from app.ai.tool_capabilities import capability_snapshot
from app.ai.lean_check import check_known_theorem
from app.security import require_admin, issue_admin_token, login_allowed, record_login_failure, clear_login_failures, record_security_event, alert_delivery_allowed, mark_alert_delivered, _LOCKOUT_SECONDS


router = APIRouter(
    prefix="/ai",
    tags=["AI"]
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


def set_task_status(request_id: str | None, status: str, stage: str, detail: str | None = None, db: Session | None = None, question: str = "", result: dict | None = None):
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


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class FeedbackRequest(BaseModel):
    rating: int
    feedback: str | None = None

class AdminLoginRequest(BaseModel):
    key: str

@router.post("/auth/login")
def admin_login(request: AdminLoginRequest, http_request: Request):
    identity = http_request.client.host if http_request.client else "unknown"
    if not login_allowed(identity):
        record_security_event("login_rate_limited", http_request, "too many failures")
        raise HTTPException(status_code=429, detail="登录失败次数过多，请 5 分钟后重试。", headers={"Retry-After": str(_LOCKOUT_SECONDS)})
    configured = os.getenv("MATH_AGENT_ADMIN_KEY", "").strip()
    if not configured or not hmac.compare_digest(request.key, configured):
        record_login_failure(identity)
        record_security_event("login_failed", http_request, "invalid key")
        raise HTTPException(status_code=401, detail="管理员密钥无效。")
    clear_login_failures(identity)
    record_security_event("login_succeeded", http_request)
    return {"access_token": issue_admin_token(configured), "token_type": "bearer", "expires_in": 3600}

@router.get("/security-events")
def security_events(event: str | None = None, ip: str | None = None, limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db)):
    query = db.query(SecurityEvent)
    if event: query = query.filter(SecurityEvent.event == event)
    if ip: query = query.filter(SecurityEvent.ip_address == ip)
    items = query.order_by(SecurityEvent.created_at.desc()).limit(limit).all()
    return {"items": [{"id": item.id, "event": item.event, "ip_address": item.ip_address,
                       "path": item.path, "detail": item.detail, "created_at": item.created_at.isoformat()} for item in items], "total": len(items)}

@router.get("/security-alerts")
def security_alerts(db: Session = Depends(get_db)):
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=10)
    recent = db.query(SecurityEvent).filter(SecurityEvent.created_at >= cutoff).all()
    counts = {}
    by_ip = {}
    for item in recent:
        counts[item.event] = counts.get(item.event, 0) + 1
        if item.ip_address and item.event in {"login_failed", "login_rate_limited", "admin_denied"}:
            by_ip[item.ip_address] = by_ip.get(item.ip_address, 0) + 1
    alerts = [{"severity": "high", "type": "ip_abuse", "ip_address": ip, "count": count,
               "message": "该 IP 最近 10 分钟出现多次管理安全事件。"} for ip, count in by_ip.items() if count >= 3]
    if counts.get("login_rate_limited", 0):
        alerts.append({"severity": "high", "type": "login_rate_limit", "count": counts["login_rate_limited"], "message": "检测到登录限流事件。"})
    return {"window_minutes": 10, "alert": bool(alerts), "alerts": alerts, "counts": counts}

@router.post("/security-alerts/notify")
def notify_security_alerts(db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    webhook = os.getenv("MATH_AGENT_ALERT_WEBHOOK", "").strip()
    if not webhook:
        raise HTTPException(status_code=503, detail="未配置 MATH_AGENT_ALERT_WEBHOOK。")
    payload = security_alerts(db)
    if not payload["alert"]:
        return {"sent": False, "reason": "no_active_alert", "alerts": []}
    signature = hashlib.sha256(json.dumps(payload["alerts"], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    allowed, retry_after = alert_delivery_allowed(signature)
    if not allowed:
        return {"sent": False, "reason": "cooldown", "retry_after": retry_after, "alerts": payload["alerts"]}
    body = json.dumps({"text": "Math Agent 安全告警", **payload}, ensure_ascii=False).encode()
    request = urllib.request.Request(webhook, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            if response.status >= 400:
                raise HTTPException(status_code=502, detail="Webhook 返回错误。")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Webhook 发送失败：{exc}") from exc
    mark_alert_delivered(signature)
    return {"sent": True, "alerts": payload["alerts"]}

class ReviewRequest(BaseModel):
    status: str
    note: str | None = None
    correctness: str = "unverified"
    conclusion: str = "unverified"
    conditions: str = "unverified"
    reasoning: str = "unverified"
    citations: str = "unverified"


class EvaluateRequest(BaseModel):
    question: str
    answer: str
    reference_answer: str | None = None
    knowledge_points: list[str] = Field(default_factory=list)


class ExactMathRequest(BaseModel):
    expression: str


class ExactCalculusRequest(BaseModel):
    operation: str
    expression: str
    variable: str = "x"
    lower: str | int | None = None
    upper: str | int | None = None


class LeanCheckRequest(BaseModel):
    theorem: str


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


class AgentClaimRequest(BaseModel):
    statement: str = Field(min_length=1, max_length=10000)
    source: str = Field(min_length=1, max_length=2000)
    depends_on: list[int] = Field(default_factory=list, max_length=100)


class AgentClaimRetraction(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class AgentSubgoalRequest(BaseModel):
    title: str
    status: str = "pending"
    depends_on: list[int] = Field(default_factory=list)
    source: str = "user"


class AgentSubgoalUpdateRequest(BaseModel):
    status: str


def record_verification(db: Session, request_id: str, result: dict):
    db.add(AgentVerificationReport(request_id=request_id, evidence_type=str(result.get("evidence_type", "tool")), status=str(result.get("status", "unknown")), subject=str(result.get("theorem") or result.get("expression") or result.get("left") or "tool result"), details=json.dumps(result, ensure_ascii=False)))


def record_failed_path(db: Session, request_id: str, action: str, reason: str, details: str | None = None):
    db.add(AgentFailedPath(request_id=request_id, action=action, reason=reason, details=details))


@router.get("/answers")
def list_answers(source: str | None = None, level: str | None = None, offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)):
    query = db.query(AnswerRecord)
    if source:
        query = query.filter(AnswerRecord.answer_source == source)
    if level == "good":
        query = query.filter(AnswerRecord.quality_score >= .75)
    elif level == "partial":
        query = query.filter(AnswerRecord.quality_score >= .5, AnswerRecord.quality_score < .75)
    elif level == "weak":
        query = query.filter(AnswerRecord.quality_score < .5)
    total = query.count()
    items = query.order_by(AnswerRecord.created_at.desc()).offset(offset).limit(limit).all()
    return {"items": [{"id": item.id, "request_id": item.request_id, "question": item.question,
                       "answer_source": item.answer_source, "quality_score": item.quality_score,
                       "duration_seconds": item.duration_seconds, "created_at": item.created_at.isoformat()}
                      for item in items], "total": total, "offset": offset, "limit": limit}


@router.get("/answers/export")
def export_answers(source: str | None = None, level: str | None = None, db: Session = Depends(get_db)):
    data = list_answers(source=source, level=level, offset=0, limit=200, db=db)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["id", "question", "answer_source", "quality_score", "duration_seconds", "created_at"])
    for item in data["items"]:
        writer.writerow([item["id"], item["question"], item["answer_source"], item["quality_score"], item["duration_seconds"], item["created_at"]])
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": "attachment; filename=answer-history.csv"})


@router.get("/answers/stats")
def answer_stats(db: Session = Depends(get_db)):
    records = db.query(AnswerRecord).all()
    feedback = db.query(AnswerFeedback).all()
    by_source = {}
    for item in records:
        bucket = by_source.setdefault(item.answer_source, {"count": 0, "average_quality": 0.0})
        bucket["count"] += 1
        bucket["average_quality"] += item.quality_score or 0.0
    for bucket in by_source.values():
        bucket["average_quality"] = round(bucket["average_quality"] / bucket["count"], 3) if bucket["count"] else 0.0
    reviewed = [item for item in db.query(AnswerReview).all() if item.correctness != "unverified"]
    correctness_counts = {status: sum(1 for item in reviewed if item.correctness == status) for status in ("correct", "partially_correct", "incorrect")}
    return {"total": len(records), "feedback_count": len(feedback), "correctness_review_count": len(reviewed), "correctness_counts": correctness_counts,
            "average_rating": round(sum(item.rating for item in feedback) / len(feedback), 2) if feedback else None,
            "by_source": by_source,
            "quality_levels": {"good": sum(1 for item in records if (item.quality_score or 0) >= .75),
                                "partial": sum(1 for item in records if .5 <= (item.quality_score or 0) < .75),
                                "weak": sum(1 for item in records if (item.quality_score or 0) < .5)}}


@router.get("/answers/{answer_id}")
def get_answer(answer_id: int, db: Session = Depends(get_db)):
    item = db.query(AnswerRecord).filter(AnswerRecord.id == answer_id).first()
    if item is None:
        raise HTTPException(status_code=404, detail="回答记录不存在。")
    feedback = db.query(AnswerFeedback).filter(AnswerFeedback.answer_id == answer_id).order_by(AnswerFeedback.created_at.desc()).all()
    return {"id": item.id, "request_id": item.request_id, "question": item.question, "answer": item.answer,
            "answer_source": item.answer_source, "quality_score": item.quality_score,
            "duration_seconds": item.duration_seconds, "created_at": item.created_at.isoformat(),
            "feedback": [{"id": entry.id, "rating": entry.rating, "feedback": entry.feedback,
                          "created_at": entry.created_at.isoformat()} for entry in feedback]}


@router.post("/answers/{answer_id}/feedback", status_code=201)
def submit_answer_feedback(answer_id: int, request: FeedbackRequest, db: Session = Depends(get_db)):
    if request.rating not in (1, 2, 3, 4, 5):
        raise HTTPException(status_code=422, detail="rating 必须是 1 到 5。")
    answer = db.query(AnswerRecord).filter(AnswerRecord.id == answer_id).first()
    if answer is None:
        raise HTTPException(status_code=404, detail="回答记录不存在。")
    item = AnswerFeedback(answer_id=answer_id, rating=request.rating, feedback=request.feedback)
    db.add(item)
    if request.rating <= 2 and db.query(AnswerReview).filter(AnswerReview.answer_id == answer_id, AnswerReview.status == "pending").first() is None:
        db.add(AnswerReview(answer_id=answer_id, note="用户评分较低，建议人工核对。"))
    db.commit()
    db.refresh(item)
    return {"id": item.id, "answer_id": item.answer_id, "rating": item.rating, "feedback": item.feedback}


@router.get("/reviews")
def list_answer_reviews(status: str = Query(default="pending"), limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)):
    query = db.query(AnswerReview).order_by(AnswerReview.created_at.desc())
    if status != "all":
        query = query.filter(AnswerReview.status == status)
    items = query.limit(limit).all()
    return {"items": [{"id": item.id, "answer_id": item.answer_id, "status": item.status, "note": item.note,
                       "correctness": item.correctness, "conclusion": item.conclusion, "conditions": item.conditions,
                       "reasoning": item.reasoning, "citations": item.citations,
                       "created_at": item.created_at.isoformat(), "reviewed_at": item.reviewed_at.isoformat() if item.reviewed_at else None}
                      for item in items], "total": len(items)}


@router.post("/answers/{answer_id}/review")
def review_answer(answer_id: int, request: ReviewRequest, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    if request.status not in {"pending", "fixed", "false_positive"}:
        raise HTTPException(status_code=422, detail="status 必须是 pending、fixed 或 false_positive。")
    if db.query(AnswerRecord).filter(AnswerRecord.id == answer_id).first() is None:
        raise HTTPException(status_code=404, detail="回答记录不存在。")
    item = db.query(AnswerReview).filter(AnswerReview.answer_id == answer_id, AnswerReview.status == "pending").order_by(AnswerReview.id.desc()).first()
    if item is None:
        item = AnswerReview(answer_id=answer_id)
        db.add(item)
    allowed = {"correct", "partially_correct", "incorrect", "unverified"}
    fields = {"correctness": request.correctness, "conclusion": request.conclusion, "conditions": request.conditions, "reasoning": request.reasoning, "citations": request.citations}
    if any(value not in allowed for value in fields.values()):
        raise HTTPException(status_code=422, detail="正确性字段必须是 correct、partially_correct、incorrect 或 unverified。")
    item.status, item.note = request.status, request.note
    for field, value in fields.items():
        setattr(item, field, value)
    item.reviewed_at = datetime.now(timezone.utc).replace(tzinfo=None) if request.status != "pending" else None
    db.commit()
    db.refresh(item)
    db.add(AnswerReviewEvent(answer_id=answer_id, review_id=item.id, action=request.status, note=request.note))
    db.commit()
    return {"id": item.id, "answer_id": item.answer_id, "status": item.status, "note": item.note, **fields}


@router.get("/answers/{answer_id}/review-events")
def answer_review_events(answer_id: int, db: Session = Depends(get_db)):
    if db.query(AnswerRecord).filter(AnswerRecord.id == answer_id).first() is None:
        raise HTTPException(status_code=404, detail="回答记录不存在。")
    items = db.query(AnswerReviewEvent).filter(AnswerReviewEvent.answer_id == answer_id).order_by(AnswerReviewEvent.created_at.desc()).all()
    return {"items": [{"id": item.id, "review_id": item.review_id, "action": item.action, "note": item.note,
                       "created_at": item.created_at.isoformat()} for item in items], "total": len(items)}


@router.post("/evaluate")
def evaluate_answer_endpoint(request: EvaluateRequest):
    """返回可解释的启发式质量评估；不把启发式分数冒充数学证明器。"""
    quality = evaluate_answer(request.answer, request.question)
    answer_text = request.answer.casefold()
    missing_points = [point for point in request.knowledge_points if point.casefold() not in answer_text]
    reference_coverage = None
    if request.reference_answer:
        reference_terms = [term for term in re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z]{3,}", request.reference_answer) if len(term) >= 2]
        reference_coverage = round(sum(term.casefold() in answer_text for term in reference_terms) / len(reference_terms), 2) if reference_terms else 1.0
    warnings = list(quality["formula"]["issues"])
    if missing_points:
        warnings.append("答案未覆盖全部指定知识点。")
    return {
        "score": quality["score"],
        # This endpoint only performs structural heuristics.  Never expose the
        # heuristic score as mathematical correctness; that requires a reviewed
        # reference answer or an explicit human review.
        "correctness": None,
        "correctness_status": "unverified",
        "completeness": round(max(0.0, quality["score"] - 0.1 * len(missing_points)), 2),
        "formula_valid": quality["formula"]["valid"],
        "logic_valid": bool(quality["checks"].get("has_reasoning") or quality["checks"].get("has_conclusion")),
        "question_type": quality["question_type"],
        "level": quality["level"],
        "checks": quality["checks"],
        "missing_points": missing_points,
        "reference_coverage": reference_coverage,
        "warnings": warnings,
    }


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


@router.get("/tools/capabilities")
def tool_capabilities():
    return capability_snapshot()


@router.post("/tools/lean-check")
def lean_check(request: LeanCheckRequest):
    try:
        return check_known_theorem(request.theorem)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/tools/counterexample-search")
def counterexample_search(request: IdentityCheckRequest):
    try:
        return check_identity(request.left, request.right, start=request.start, end=request.end)
    except ExactMathError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/agent/plan")
def agent_plan(request: AgentPlanRequest):
    try:
        return plan_next_action(request.question, evidence=request.evidence, iterations=request.iterations, parameters=request.parameters)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/agent/step")
def agent_step(request: AgentStepRequest, db: Session = Depends(get_db)):
    """Plan and execute one allowlisted agent action."""
    request_id = request.request_id or uuid4().hex[:12]
    try:
        plan = plan_next_action(request.question, evidence=request.evidence, iterations=request.iterations, parameters=request.parameters)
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
    set_task_status(request_id, "running", f"执行动作：{action}", db=db, question=request.question)
    try:
        if action == "retrieve_knowledge":
            matched = safe_semantic_retrieve_concepts(db, request.question)
            sources = retrieve_audited_sources(db, request.question, matched)
            result = {
                "status": "retrieved",
                "concepts": [{"id": item["concept"].id, "name": item["concept"].name, "type": item["concept"].type, "similarity": item.get("similarity", 0.0)} for item in matched],
                "sources": sources,
                "evidence_type": "knowledge_retrieval",
                "assumptions": "仅返回本地知识库命中与人工审核片段；未命中不代表相关知识不存在。",
            }
        elif action == "draft_proof":
            question = str(parameters.get("question") or request.question)
            concepts = parameters.get("concepts") or []
            sources = parameters.get("sources") or []
            draft = call_deepseek(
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
            result = check_known_theorem(str(theorem))
        elif action == "review_proof":
            proof = parameters.get("proof")
            if not proof:
                raise HTTPException(status_code=422, detail="review_proof 需要 proof 参数。")
            review = analyze_proof(ProofAnalyzeRequest(question=request.question, proof=str(proof)), db)
            result = {"status": "local_rule_reviewed" if review.get("review_source") == "local_rule_fallback" else "model_reviewed", "review": review, "assumptions": "审查结果不是形式化证明；本地规则审查只检查文本结构。"}
        elif action == "revise_answer":
            answer = parameters.get("answer")
            feedback = parameters.get("feedback")
            if not answer or not feedback:
                raise HTTPException(status_code=422, detail="revise_answer 需要 answer 和 feedback 参数。")
            revised = call_deepseek(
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
            first_review = analyze_proof(ProofAnalyzeRequest(question=request.question, proof=str(proof)), db)
            if first_review.get("review_source") == "local_rule_fallback":
                result = {"status": "local_rule_reviewed", "review": first_review, "revised": False, "assumptions": "本地结构审查不触发模型自动修订，也不构成数学正确性证明。"}
            elif first_review.get("valid"):
                result = {"status": "model_reviewed", "review": first_review, "revised": False, "assumptions": "模型审查未发现问题，仍不是形式化证明。"}
            else:
                revised = call_deepseek(
                    messages=[
                        {"role": "system", "content": "你是严谨的中文数学教师。根据审查意见修订证明，只输出修订后的证明；不要声称已经形式化验证。"},
                        {"role": "user", "content": f"题目：{request.question}\n原证明：{proof}\n审查意见：{json.dumps(first_review, ensure_ascii=False)}"},
                    ], max_retries=1, max_tokens=1800, circuit_enabled=True,
                )
                second_review = analyze_proof(ProofAnalyzeRequest(question=request.question, proof=str(revised)), db)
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
            record_verification(db, request_id, result)
        set_task_status(request_id, "tool_completed", f"动作完成：{action}", db=db, question=request.question, result={"action": action, "tool_result": result})
        return {"request_id": request_id, "plan": plan, "action": action, "result": result, "completed": result.get("status") in {"computed", "counterexample_found", "formally_verified"}}
    except HTTPException:
        record_failed_path(db, request_id, action, "invalid_parameters")
        db.commit()
        set_task_status(request_id, "failed", f"动作参数无效：{action}", db=db, question=request.question)
        raise
    except ExactMathError as exc:
        record_failed_path(db, request_id, action, "tool_error", str(exc))
        db.commit()
        set_task_status(request_id, "failed", f"动作执行失败：{action}", str(exc), db=db, question=request.question)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        record_failed_path(db, request_id, action, "tool_error", str(exc))
        db.commit()
        set_task_status(request_id, "failed", f"动作参数无效：{action}", str(exc), db=db, question=request.question)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        record_failed_path(db, request_id, action, "action_execution_failed", str(exc)[:1000])
        db.commit()
        set_task_status(request_id, "failed", f"动作执行失败：{action}", str(exc)[:1000], db=db, question=request.question)
        raise HTTPException(status_code=503, detail=f"动作执行失败：{type(exc).__name__}") from exc


@router.post("/agent/run")
def agent_run(request: AgentRunRequest, db: Session = Depends(get_db)):
    return _execute_agent_run(request, db)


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
    # Claim the exact persisted revision atomically across threads/processes.
    # A second reader must not execute using a stale clarification snapshot.
    claimed = db.query(AITaskStatus).filter(
        AITaskStatus.request_id == request_id,
        AITaskStatus.status == "succeeded",
        AITaskStatus.result_json == task.result_json,
    ).update({AITaskStatus.status: "running", AITaskStatus.stage: "正在恢复受控任务"}, synchronize_session=False)
    db.commit()
    if claimed != 1:
        raise HTTPException(status_code=409, detail="任务状态已变化或正在恢复，请刷新后重试。")
    return _execute_agent_run(AgentRunRequest(question=task.question, request_id=request_id,
        max_steps=state["max_steps"], max_elapsed_seconds=state["max_elapsed_seconds"], parameters=parameters), db, saved)


def _execute_agent_run(request: AgentRunRequest, db: Session, resume: dict | None = None):
    """Run a bounded local agent loop and persist every action as a task event."""
    if request.max_steps < 1 or request.max_steps > 8:
        raise HTTPException(status_code=422, detail="max_steps 必须在 1 到 8 之间。")
    request_id = request.request_id or uuid4().hex[:12]
    # The request ID is the persistent task key. Reusing one could append new
    # actions to an old task with a different goal, so reject collisions.
    if resume is None and db.query(AITaskStatus).filter(AITaskStatus.request_id == request_id).first() is not None:
        raise HTTPException(status_code=409, detail="request_id 已存在；请为本次任务使用新的标识。")
    evidence: list[dict] = [item for item in (resume or {}).get("evidence", []) if item.get("status") != "needs_clarification"]
    trace: list[dict] = list((resume or {}).get("trace", []))
    parameters = dict(request.parameters or {})
    set_task_status(request_id, "running", "开始受控智能体循环", db=db, question=request.question)
    terminal_status = "inconclusive"
    loop_started = time.monotonic()
    stop_reason = None
    executed_actions: set[str] = set()
    active_attempt = None
    try:
        for iteration in range(len(trace), request.max_steps):
            if time.monotonic() - loop_started >= request.max_elapsed_seconds:
                terminal_status = "budget_exhausted"
                stop_reason = "elapsed_time_budget"
                break
            plan = plan_next_action(request.question, evidence=evidence, iterations=iteration, parameters=parameters)
            action = plan["action"]
            action_parameters = {**plan.get("parameters", {}), **parameters}
            action_key = json.dumps({"action": action, "parameters": action_parameters}, sort_keys=True, ensure_ascii=False)
            if action_key in executed_actions:
                terminal_status = "inconclusive"
                stop_reason = "repeated_action"
                break
            executed_actions.add(action_key)
            action_started = time.monotonic()
            active_attempt = {"iteration": iteration, "action": action, "parameters": action_parameters}
            step_result = agent_step(AgentStepRequest(
                question=request.question,
                request_id=request_id,
                action=action,
                parameters=action_parameters,
                evidence=evidence,
                iterations=iteration,
                approved_plan=plan,
            ), db)
            result = step_result["result"]
            active_attempt = None
            trace.append({"iteration": iteration, "action": action, "parameters": action_parameters,
                          "duration_seconds": round(time.monotonic() - action_started, 6), "result": result})
            # Preserve the action result's top-level fields for existing clients
            # while tagging provenance for evidence-aware planning.
            evidence.append({**result, "action": action, "result": result})
            status = result.get("status")
            if status == "needs_clarification":
                terminal_status = "needs_clarification"
                break
            if status in {"computed", "formally_verified", "symbolically_verified"}:
                terminal_status = "completed_with_evidence"
                break
            if status == "counterexample_found":
                terminal_status = "refuted"
                break
            if status == "identity_disproved":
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
        budget = {"max_steps": request.max_steps, "max_elapsed_seconds": request.max_elapsed_seconds, "elapsed_seconds": round(time.monotonic() - loop_started, 3), "enforcement": "between_actions"}
        resume_state = {"parameters": parameters, "max_steps": request.max_steps, "max_elapsed_seconds": max(0.0, request.max_elapsed_seconds - (time.monotonic() - loop_started))}
        set_task_status(request_id, "succeeded", f"智能体循环结束：{terminal_status}", db=db, question=request.question, result={"status": terminal_status, "trace": trace, "evidence": evidence, "stop_reason": stop_reason, "budget": budget, "resume_state": resume_state})
        return {"request_id": request_id, "status": terminal_status, "trace": trace, "evidence": evidence, "steps": len(trace), "stop_reason": stop_reason, "budget": budget}
    except ExactMathError as exc:
        set_task_status(request_id, "failed", "智能体工具执行失败", str(exc), db=db, question=request.question)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        record_failed_path(db, request_id, "agent_run", "action_execution_failed", str(exc)[:1000])
        db.commit()
        if active_attempt is not None:
            active_attempt = {**active_attempt, "status": "failed", "error": str(exc)[:1000], "duration_seconds": round(time.monotonic() - action_started, 6)}
        failed_result = {"request_id": request_id, "status": "failed", "trace": trace, "evidence": evidence, "steps": len(trace), "error": str(exc), "failed_attempt": active_attempt}
        set_task_status(request_id, "failed", "智能体动作执行失败", str(exc)[:1000], db=db, question=request.question, result=failed_result)
        return failed_result
@router.get("/answers/{answer_id}/evidence")
def answer_evidence(answer_id: int, db: Session = Depends(get_db)):
    if db.query(AnswerRecord).filter(AnswerRecord.id == answer_id).first() is None:
        raise HTTPException(status_code=404, detail="回答记录不存在。")
    items = db.query(AnswerEvidence).filter(AnswerEvidence.answer_id == answer_id).order_by(AnswerEvidence.id.asc()).all()
    return {"items": [{
        "id": item.id, "answer_id": item.answer_id, "evidence_type": item.evidence_type,
        "status": item.status, "subject": item.subject, "method": item.method,
        "assumptions": item.assumptions, "details": item.details,
        "created_at": item.created_at.isoformat(),
    } for item in items], "total": len(items)}


@router.get("/health")
def ai_health():
    """返回 AI 调用计数和最近失败，便于定位 DeepSeek 不稳定。"""
    metrics = snapshot()
    total = metrics["requests"]
    metrics["success_rate"] = round(metrics["successes"] / total, 4) if total else None
    metrics["average_duration_seconds"] = round(metrics.pop("duration_total") / total, 3) if total else None
    samples = metrics.pop("first_token_samples")
    metrics["average_first_token_seconds"] = round(metrics.pop("first_token_total") / samples, 3) if samples else None
    metrics["retry_queue"] = queue_stats()
    metrics["model_circuit"] = circuit_snapshot()
    metrics["primary_model_configured"] = bool(primary_api_key)
    metrics["primary_model"] = primary_model
    metrics["primary_base_url"] = primary_base_url
    metrics["primary_timeout_seconds"] = primary_timeout
    metrics["request_budget_seconds"] = REQUEST_BUDGET_SECONDS
    metrics["backup_model_configured"] = backup_client is not None
    metrics["request_logs_deleted"] = cleanup_request_logs()
    return metrics


@router.get("/tasks")
def list_task_statuses(status: str | None = None, offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)):
    query = db.query(AITaskStatus)
    if status:
        query = query.filter(AITaskStatus.status == status)
    total = query.count()
    items = query.order_by(AITaskStatus.updated_at.desc()).offset(offset).limit(limit).all()
    return {"items": [{"request_id": item.request_id, "question": item.question, "status": item.status,
                        "stage": item.stage, "detail": item.detail,
                        "goal": item.goal, "termination_reason": item.termination_reason,
                        "updated_at": item.updated_at.isoformat() if item.updated_at else None} for item in items],
            "total": total, "offset": offset, "limit": limit}


@router.post("/tasks/cleanup")
def cleanup_task_statuses(older_than_days: int = Query(default=30, ge=1, le=3650), db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=older_than_days)
    terminal = ("succeeded", "failed", "cancelled")
    deleted = db.query(AITaskStatus).filter(AITaskStatus.status.in_(terminal), AITaskStatus.updated_at < cutoff).delete(synchronize_session=False)
    db.commit()
    return {"deleted": deleted, "older_than_days": older_than_days, "cutoff": cutoff.isoformat()}


@router.get("/tasks/{request_id}/events")
def task_events(request_id: str, db: Session = Depends(get_db)):
    if db.query(AITaskStatus).filter(AITaskStatus.request_id == request_id).first() is None:
        raise HTTPException(status_code=404, detail="未找到该问答任务。")
    items = db.query(AgentTaskEvent).filter(AgentTaskEvent.request_id == request_id).order_by(AgentTaskEvent.id.asc()).all()
    return {"request_id": request_id, "items": [{
        "id": item.id, "status": item.status, "stage": item.stage,
        "detail": item.detail, "created_at": item.created_at.isoformat(),
    } for item in items], "total": len(items)}


@router.get("/tasks/{request_id}/subgoals")
def list_subgoals(request_id: str, db: Session = Depends(get_db)):
    items = db.query(AgentSubgoal).filter(AgentSubgoal.request_id == request_id).order_by(AgentSubgoal.id.asc()).all()
    return {"request_id": request_id, "items": [{
        "id": item.id, "title": item.title, "status": item.status,
        "depends_on": json.loads(item.depends_on or "[]"), "source": item.source,
        "created_at": item.created_at.isoformat(), "updated_at": item.updated_at.isoformat(),
    } for item in items], "total": len(items)}


def claim_payload(item):
    return {"id": item.id, "request_id": item.request_id, "statement": item.statement,
            "status": item.status, "source": item.source, "depends_on": json.loads(item.depends_on),
            "invalidation_reason": item.invalidation_reason}


@router.get("/tasks/{request_id}/claims")
def list_claims(request_id: str, db: Session = Depends(get_db)):
    items = db.query(AgentClaim).filter(AgentClaim.request_id == request_id).order_by(AgentClaim.id).all()
    return {"items": [claim_payload(item) for item in items], "total": len(items)}


@router.post("/tasks/{request_id}/claims", status_code=201)
def create_claim(request_id: str, request: AgentClaimRequest, db: Session = Depends(get_db)):
    if not request.statement.strip() or not request.source.strip():
        raise HTTPException(status_code=422, detail="命题与来源不能为空。")
    if db.query(AITaskStatus).filter(AITaskStatus.request_id == request_id).first() is None:
        raise HTTPException(status_code=404, detail="任务不存在。")
    parents = db.query(AgentClaim).filter(AgentClaim.request_id == request_id, AgentClaim.id.in_(request.depends_on)).all()
    if len(parents) != len(set(request.depends_on)):
        raise HTTPException(status_code=422, detail="依赖必须属于同一任务且已经存在。")
    blocked = any(parent.status in {"retracted", "needs_review"} for parent in parents)
    item = AgentClaim(request_id=request_id, statement=request.statement.strip(), source=request.source.strip(),
                      depends_on=json.dumps(sorted(set(request.depends_on))), status="needs_review" if blocked else "unverified",
                      invalidation_reason="上游依赖已失效" if blocked else None)
    db.add(item)
    db.commit()
    db.refresh(item)
    return claim_payload(item)


@router.post("/tasks/{request_id}/claims/{claim_id}/retract")
def retract_claim(request_id: str, claim_id: int, request: AgentClaimRetraction, db: Session = Depends(get_db)):
    if not request.reason.strip():
        raise HTTPException(status_code=422, detail="撤回原因不能为空。")
    items = db.query(AgentClaim).filter(AgentClaim.request_id == request_id).all()
    target = next((item for item in items if item.id == claim_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="命题不存在。")
    target.status = "retracted"
    target.invalidation_reason = request.reason.strip()
    affected = {claim_id}
    while True:
        descendants = [item for item in items if item.id not in affected and affected.intersection(json.loads(item.depends_on))]
        if not descendants:
            break
        for item in descendants:
            affected.add(item.id)
            if item.status != "retracted":
                item.status = "needs_review"
                item.invalidation_reason = f"依赖命题 {claim_id} 已撤回：{request.reason.strip()}"
    db.commit()
    task = db.query(AITaskStatus).filter(AITaskStatus.request_id == request_id).first()
    if task is not None:
        saved = json.loads(task.result_json or "{}")
        # Preserve original tool evidence as history; a withdrawn assumption
        # does not mean the historical computation itself became false.
        saved.setdefault("status_before_claim_review", saved.get("status"))
        saved["status"] = "needs_review"
        saved["claim_review"] = {"retracted_claim_id": claim_id, "affected_ids": sorted(affected),
                                 "reason": request.reason.strip(), "scope": "task_claim_dependencies"}
        task.termination_reason = "claim_retracted"
        set_task_status(request_id, "needs_review", "任务含已撤回前提，需要复核依赖结论",
                        request.reason.strip(), db=db, result=saved)
    return {"affected_ids": sorted(affected), "items": [claim_payload(item) for item in items if item.id in affected]}


@router.post("/tasks/{request_id}/subgoals", status_code=201)
def create_subgoal(request_id: str, request: AgentSubgoalRequest, db: Session = Depends(get_db)):
    if not request.title.strip():
        raise HTTPException(status_code=422, detail="子目标标题不能为空。")
    if request.status not in {"pending", "running", "completed", "blocked", "refuted"}:
        raise HTTPException(status_code=422, detail="无效的子目标状态。")
    item = AgentSubgoal(request_id=request_id, title=request.title.strip(), status=request.status,
                        depends_on=json.dumps(request.depends_on, ensure_ascii=False), source=request.source)
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"id": item.id, "request_id": item.request_id, "title": item.title, "status": item.status,
            "depends_on": request.depends_on, "source": item.source}


@router.patch("/tasks/{request_id}/subgoals/{subgoal_id}")
def update_subgoal(request_id: str, subgoal_id: int, request: AgentSubgoalUpdateRequest, db: Session = Depends(get_db)):
    if request.status not in {"pending", "running", "completed", "blocked", "refuted"}:
        raise HTTPException(status_code=422, detail="无效的子目标状态。")
    item = db.query(AgentSubgoal).filter(AgentSubgoal.id == subgoal_id, AgentSubgoal.request_id == request_id).first()
    if item is None:
        raise HTTPException(status_code=404, detail="未找到该任务子目标。")
    item.status = request.status
    db.commit()
    db.refresh(item)
    return {"id": item.id, "request_id": item.request_id, "title": item.title, "status": item.status,
            "depends_on": json.loads(item.depends_on or "[]"), "source": item.source, "updated_at": item.updated_at.isoformat()}


@router.get("/tasks/{request_id}/verification-reports")
def verification_reports(request_id: str, db: Session = Depends(get_db)):
    items = db.query(AgentVerificationReport).filter(AgentVerificationReport.request_id == request_id).order_by(AgentVerificationReport.id.asc()).all()
    return {"request_id": request_id, "items": [{"id": x.id, "evidence_type": x.evidence_type, "status": x.status, "subject": x.subject, "details": json.loads(x.details or "{}"), "created_at": x.created_at.isoformat()} for x in items], "total": len(items)}


@router.get("/tasks/{request_id}/failed-paths")
def failed_paths(request_id: str, db: Session = Depends(get_db)):
    items = db.query(AgentFailedPath).filter(AgentFailedPath.request_id == request_id).order_by(AgentFailedPath.id.asc()).all()
    return {"request_id": request_id, "items": [{"id": x.id, "action": x.action, "reason": x.reason, "details": x.details, "created_at": x.created_at.isoformat()} for x in items], "total": len(items)}


@router.post("/tasks/{request_id}/retry")
def retry_task(request_id: str, db: Session = Depends(get_db)):
    item = db.query(AITaskStatus).filter(AITaskStatus.request_id == request_id).first()
    if item is None:
        raise HTTPException(status_code=404, detail="未找到该问答任务。")
    if item.status not in {"failed", "cancelled"}:
        raise HTTPException(status_code=409, detail="只有失败或取消的任务可以重新执行。")
    job_id = enqueue("answer", item.question, max_attempts=2, priority=8)
    set_task_status(request_id, "queued", "已重新加入重试队列", f"retry_job_id={job_id}", db=db, question=item.question)
    return {"request_id": request_id, "job_id": job_id, "status": "queued"}


@router.get("/tasks/{request_id}")
def task_status(request_id: str, db: Session = Depends(get_db)):
    """Return the live in-process state plus the durable request-log result."""
    with _task_status_lock:
        live = dict(_task_status.get(request_id, {}))
    persisted = db.query(AITaskStatus).filter(AITaskStatus.request_id == request_id).first()
    if persisted:
        live.update({"request_id": persisted.request_id, "status": persisted.status, "stage": persisted.stage,
                     "detail": persisted.detail, "question": persisted.question,
                     "goal": persisted.goal, "termination_reason": persisted.termination_reason,
                     "evidence_summary": json.loads(persisted.evidence_summary) if persisted.evidence_summary else None,
                     "updated_at": persisted.updated_at.isoformat() if persisted.updated_at else live.get("updated_at")})
        if persisted.result_json:
            try:
                live["result"] = json.loads(persisted.result_json)
            except json.JSONDecodeError:
                pass
    log = db.query(AIRequestLog).filter(AIRequestLog.request_id == request_id).order_by(AIRequestLog.id.desc()).first()
    if log:
        live.update({
            "status": log.status,
            "error_code": log.error_code,
            "error_detail": log.error_detail,
            "duration_seconds": log.duration_seconds,
            "updated_at": log.created_at.isoformat() if log.created_at else live.get("updated_at"),
        })
    if not live:
        raise HTTPException(status_code=404, detail="未找到该问答任务。")
    stream_result = _stream_results.get(request_id)
    if stream_result:
        live["result"] = stream_result["value"]
    return live

@router.get("/metrics", response_class=PlainTextResponse)
def prometheus_metrics():
    metrics = snapshot()
    backup_status_path = os.getenv("MATH_AGENT_BACKUP_STATUS_FILE", "backups/backup-status.json")
    try:
        with open(backup_status_path, encoding="utf-8") as stream:
            automated_backup = json.load(stream)
    except (OSError, json.JSONDecodeError):
        automated_backup = {"status": "unknown", "timestamp": 0}
    total = metrics["requests"]
    lines = [
        "# HELP math_agent_requests_total Total AI requests.",
        "# TYPE math_agent_requests_total counter",
        f"math_agent_requests_total {metrics['requests']}",
        f"math_agent_requests_succeeded_total {metrics['successes']}",
        f"math_agent_requests_failed_total {metrics['failures']}",
        f"math_agent_retries_total {metrics['retries']}",
        f"math_agent_slow_requests_total {metrics['slow_requests']}",
        f"math_agent_duration_seconds_total {metrics['duration_total']:.6f}",
        f"math_agent_cache_entries {len(_answer_cache)}",
        f"math_agent_cache_hits_total {_cache_metrics['hits']}",
        f"math_agent_cache_misses_total {_cache_metrics['misses']}",
        f"math_agent_backups_succeeded_total {metrics['backups_succeeded']}",
        f"math_agent_backups_failed_total {metrics['backups_failed']}",
        f"math_agent_last_backup_timestamp {metrics['last_backup_timestamp']}",
        f"math_agent_automated_backup_success {1 if automated_backup.get('status') == 'succeeded' else 0}",
        f"math_agent_automated_backup_failure {1 if automated_backup.get('status') == 'failed' else 0}",
        f"math_agent_automated_backup_timestamp {automated_backup.get('timestamp', 0)}",
        f"math_agent_success_ratio {metrics['successes'] / total if total else 0:.6f}",
    ]
    for status, count in queue_stats().items():
        lines.append(f'math_agent_retry_queue_jobs{{status="{status}"}} {count}')
    return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")


def cleanup_request_logs(retention_days: int = 30):
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=retention_days)
    db = SessionLocal()
    try:
        deleted = db.query(AIRequestLog).filter(AIRequestLog.created_at < cutoff).delete(synchronize_session=False)
        db.commit()
        return deleted
    finally:
        db.close()


def _parse_log_datetime(value: str | None):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"无效的时间格式：{value}，请使用 ISO 8601。") from exc


def _request_log_query(db: Session, status: str | None, since: str | None, until: str | None):
    if status and status not in {"succeeded", "failed"}:
        raise HTTPException(status_code=400, detail="status 只能是 succeeded 或 failed。")
    query = db.query(AIRequestLog)
    if status:
        query = query.filter(AIRequestLog.status == status)
    start, end = _parse_log_datetime(since), _parse_log_datetime(until)
    if start:
        query = query.filter(AIRequestLog.created_at >= start)
    if end:
        query = query.filter(AIRequestLog.created_at <= end)
    return query.order_by(AIRequestLog.created_at.desc())


def _request_log_item(log):
    return {"request_id": log.request_id, "question": log.question, "status": log.status,
            "duration_seconds": log.duration_seconds, "error_code": log.error_code,
            "error_detail": log.error_detail, "created_at": log.created_at.isoformat() if log.created_at else None}


@router.get("/requests")
def list_request_logs(status: str | None = Query(default=None), since: str | None = Query(default=None), until: str | None = Query(default=None), limit: int = Query(default=50, ge=1, le=500), db: Session = Depends(get_db)):
    filtered = _request_log_query(db, status, since, until)
    total = filtered.count()
    items = filtered.limit(limit).all()
    return {"items": [_request_log_item(log) for log in items], "total": total, "limit": limit}


@router.get("/requests/export")
def export_request_logs(status: str | None = Query(default=None), since: str | None = Query(default=None), until: str | None = Query(default=None), db: Session = Depends(get_db)):
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=["request_id", "question", "status", "duration_seconds", "error_code", "error_detail", "created_at"])
    writer.writeheader()
    for log in _request_log_query(db, status, since, until).limit(5000).all():
        writer.writerow(_request_log_item(log))
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": "attachment; filename=ai-request-logs.csv"})


@router.get("/requests/{request_id}")
def get_request_log(request_id: str, db: Session = Depends(get_db)):
    logs = db.query(AIRequestLog).filter(AIRequestLog.request_id == request_id).order_by(AIRequestLog.created_at.desc()).all()
    if not logs:
        raise HTTPException(status_code=404, detail="请求追踪记录不存在。")
    return {"request_id": request_id, "items": [{"status": log.status, "duration_seconds": log.duration_seconds, "error_code": log.error_code, "error_detail": log.error_detail, "created_at": log.created_at.isoformat() if log.created_at else None} for log in logs]}


def log_request_failure(db: Session, request_id: str, question: str, started_at: float, exc):
    code, detail = ("http_error", str(exc.detail)) if isinstance(exc, HTTPException) else classify_ai_error(exc)
    db.add(AIRequestLog(request_id=request_id, question=question, status="failed", duration_seconds=round(time.perf_counter() - started_at, 3), error_code=code, error_detail=detail))
    db.commit()


@router.post("/retry-queue")
def create_retry_job(request: RetryRequest):
    if request.operation not in {"related_graph", "answer"} or not request.question.strip() or request.priority not in {0, 10}:
        raise HTTPException(status_code=422, detail="仅支持对非空问题重试回答或相关知识图谱。")
    return enqueue(request.operation, request.question.strip(), priority=request.priority, conversation_id=request.conversation_id)


@router.post("/retry-queue/{job_id}/retry")
def retry_failed_job(job_id: str, db: Session = Depends(get_db)):
    job = db.query(AIRetryJob).filter(AIRetryJob.id == job_id).first()
    if job is None:
        raise HTTPException(status_code=404, detail="重试任务不存在。")
    if job.status not in {"failed", "succeeded"}:
        raise HTTPException(status_code=409, detail="任务仍在处理中，不能重复触发。")
    return enqueue(job.operation, job.question, job.max_attempts, priority=5, conversation_id=job.conversation_id)


@router.get("/retry-queue/{job_id}")
def retry_job_status(job_id: str):
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="重试任务不存在或已过期。")
    return job


@router.post("/retry-queue/{job_id}/cancel")
def cancel_retry_job(job_id: str):
    job = cancel_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="重试任务不存在。")
    return job


@router.get("/retry-queue")
def list_retry_jobs(limit: int = Query(default=20, ge=1, le=100), db: Session = Depends(get_db)):
    jobs = db.query(AIRetryJob).order_by(AIRetryJob.created_at.desc()).limit(limit).all()
    return {"items": [{"id": job.id, "operation": job.operation, "question": job.question, "conversation_id": job.conversation_id, "status": job.status, "attempts": job.attempts, "max_attempts": job.max_attempts, "error": job.error, "created_at": job.created_at.isoformat() if job.created_at else None, "updated_at": job.updated_at.isoformat() if job.updated_at else None} for job in jobs]}


@router.get("/retry-alerts")
def retry_alerts(window_minutes: int = Query(default=60, ge=1, le=10080), db: Session = Depends(get_db)):
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=window_minutes)
    jobs = db.query(AIRetryJob).filter(AIRetryJob.status == "failed", AIRetryJob.updated_at >= cutoff).order_by(AIRetryJob.updated_at.desc()).limit(20).all()
    trend = {}
    for job in jobs:
        if job.updated_at:
            bucket = job.updated_at.replace(minute=0, second=0, microsecond=0).isoformat()
            trend[bucket] = trend.get(bucket, 0) + 1
    provider_stats = snapshot().get("providers", {})
    provider_failure_rates = {}
    for name, value in provider_stats.items():
        total = (value.get("successes") or 0) + (value.get("failures") or 0)
        provider_failure_rates[name] = {"successes": value.get("successes", 0), "failures": value.get("failures", 0),
                                        "failure_rate": round(value.get("failures", 0) / total, 4) if total else None,
                                        "state": value.get("state", "unknown")}
    return {"window_minutes": window_minutes, "alert": bool(jobs), "failed_count": len(jobs),
            "trend_by_hour": [{"hour": hour, "failed_count": count} for hour, count in sorted(trend.items())],
            "provider_failure_rates": provider_failure_rates,
            "items": [{"id": job.id, "question": job.question, "attempts": job.attempts,
                       "max_attempts": job.max_attempts, "error": job.error,
                       "updated_at": job.updated_at.isoformat() if job.updated_at else None} for job in jobs]}


@router.get("/ops-dashboard")
def operations_dashboard(window_minutes: int = Query(default=60, ge=1, le=10080), db: Session = Depends(get_db)):
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=window_minutes)
    answers = db.query(AnswerRecord).filter(AnswerRecord.created_at >= cutoff).all()
    failed_jobs = db.query(AIRetryJob).filter(AIRetryJob.status == "failed", AIRetryJob.updated_at >= cutoff).count()
    quality_values = [item.quality_score for item in answers if item.quality_score is not None]
    durations = [item.duration_seconds for item in answers if item.duration_seconds is not None]
    by_source = {}
    for item in answers:
        bucket = by_source.setdefault(item.answer_source, {"count": 0, "average_quality": 0.0, "average_duration_seconds": 0.0})
        bucket["count"] += 1
        bucket["average_quality"] += item.quality_score or 0.0
        bucket["average_duration_seconds"] += item.duration_seconds or 0.0
    for bucket in by_source.values():
        count = bucket["count"] or 1
        bucket["average_quality"] = round(bucket["average_quality"] / count, 3)
        bucket["average_duration_seconds"] = round(bucket["average_duration_seconds"] / count, 3)
    provider_stats = snapshot().get("providers", {})
    provider_failure_rates = {}
    for name, value in provider_stats.items():
        total = (value.get("successes") or 0) + (value.get("failures") or 0)
        provider_failure_rates[name] = {"failure_rate": round(value.get("failures", 0) / total, 4) if total else None,
                                        "successes": value.get("successes", 0), "failures": value.get("failures", 0), "state": value.get("state", "unknown")}
    return {"window_minutes": window_minutes, "answer_count": len(answers), "average_quality": round(sum(quality_values) / len(quality_values), 3) if quality_values else None,
            "average_duration_seconds": round(sum(durations) / len(durations), 3) if durations else None,
            "failed_retry_jobs": failed_jobs, "by_source": by_source, "provider_failure_rates": provider_failure_rates,
            "health": "degraded" if failed_jobs else "healthy"}


@router.get("/ops-dashboard/export")
def export_operations_dashboard(window_minutes: int = Query(default=60, ge=1, le=10080), db: Session = Depends(get_db)):
    data = operations_dashboard(window_minutes=window_minutes, db=db)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["metric", "value"])
    for key in ("window_minutes", "answer_count", "average_quality", "average_duration_seconds", "failed_retry_jobs", "health"):
        writer.writerow([key, data.get(key)])
    for source, value in data.get("by_source", {}).items():
        writer.writerow([f"source.{source}.count", value.get("count")])
        writer.writerow([f"source.{source}.average_quality", value.get("average_quality")])
        writer.writerow([f"source.{source}.average_duration_seconds", value.get("average_duration_seconds")])
    for provider, value in data.get("provider_failure_rates", {}).items():
        writer.writerow([f"provider.{provider}.failure_rate", value.get("failure_rate")])
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": "attachment; filename=ai-operations-dashboard.csv"})




class AskRequest(BaseModel):
    question: str
    current_question: str | None = None
    agent_mode: bool = False
    agent_parameters: dict = Field(default_factory=dict)
    teaching_mode: Literal["explain", "hint"] = "explain"
    deep_thinking: bool = False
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


class RelatedGraphRequest(BaseModel):
    question: str
    conversation_id: int | None = None


class GraphCandidateUpdateRequest(BaseModel):
    graph: dict


class TextbookEvidenceReview(BaseModel):
    subject_type: Literal['node', 'edge']
    subject_key: str = Field(min_length=1, max_length=240)
    page: int = Field(ge=1)
    excerpt: str = Field(min_length=5, max_length=1200)


class GraphCandidateBatchRequest(BaseModel):
    candidate_ids: list[int]


class RetryRequest(BaseModel):
    operation: str = "related_graph"
    question: str
    conversation_id: int | None = None
    priority: int = 0


def record_candidate_event(db: Session, candidate_id: int, action: str, detail: dict | None = None):
    db.add(GraphCandidateEvent(candidate_id=candidate_id, action=action, detail_json=json.dumps(detail or {}, ensure_ascii=False)))


class ProofAnalyzeRequest(BaseModel):
    question: str
    proof: str


@router.post("/proof-analyze")
def analyze_proof(
    request: ProofAnalyzeRequest,
    db: Session = Depends(get_db),
):
    """分析用户证明的步骤、逻辑缺口和相关知识点。"""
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
    return {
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


# ============================================================
# Safe AI retrieval
# ============================================================

_SEMANTIC_RETRIEVAL_CACHE: dict[tuple[int, int, str], tuple[float, list[tuple[int, float, str]]]] = {}
_SEMANTIC_CACHE_TTL = 300.0


def safe_semantic_retrieve_concepts(
    db: Session,
    question: str,
    local_only: bool = False,
):
    """
    知识点语义检索（本地粗排 + 别名/词元打分优先，减少远程阻塞等待）。

    返回结构：[{"concept": Concept, "similarity": float, "reason": str}]
    """
    from app.ai.concept_matcher import rank_local_concepts

    normalized_question = "".join((question or "").lower().split())
    if not normalized_question:
        return []

    concepts = db.query(Concept).all()
    if not concepts:
        return []
    aliases = db.query(ConceptAlias).all()

    local_ranked = rank_local_concepts(concepts, aliases, question, limit=6)
    # Strong local hit (exact name, alias, or high lexical overlap >= 0.72): return immediately (<5ms).
    if local_ranked and local_ranked[0]["similarity"] >= 0.72:
        return local_ranked[:5]

    # Short unmatched queries or local_only mode skip remote semantic LLM calls.
    if local_only or len(normalized_question) <= 20:
        if not local_ranked:
            print("[AI] skipping semantic retrieval for short unmatched query")
        return local_ranked[:5]

    bind_key = id(db.get_bind())
    cache_key = (bind_key, _knowledge_version, normalized_question[:240])
    now = time.monotonic()
    cached_entry = _SEMANTIC_RETRIEVAL_CACHE.get(cache_key)
    if cached_entry and now - cached_entry[0] < _SEMANTIC_CACHE_TTL:
        by_id = {c.id: c for c in concepts}
        rebuilt = [
            {"concept": by_id[cid], "similarity": sim, "reason": reason}
            for cid, sim, reason in cached_entry[1]
            if cid in by_id
        ]
        if rebuilt:
            return rebuilt

    try:
        semantic_matches = semantic_retrieve_concepts(
            db,
            question,
            limit=6,
            concepts=concepts,
            aliases=aliases,
        )
        result = semantic_matches or local_ranked[:5]
        if len(_SEMANTIC_RETRIEVAL_CACHE) > 256:
            _SEMANTIC_RETRIEVAL_CACHE.clear()
        _SEMANTIC_RETRIEVAL_CACHE[cache_key] = (
            now,
            [(item["concept"].id, float(item.get("similarity") or 0.0), str(item.get("reason") or "")) for item in result],
        )
        return result
    except Exception as exc:
        print(
            "[AI] semantic concept retrieval failed:",
            repr(exc)
        )
        return local_ranked[:5]


def safe_search_similar_problems(
    db: Session,
    question: str,
    concept_ids: list[int],
):
    """
    历史相似题目检索。

    如果语义排序 API 失败，
    至少返回基于知识点召回的历史题目。
    """

    try:
        return search_similar_problems(
            db=db,
            question=question,
            concept_ids=concept_ids,
            candidate_limit=10,
            result_limit=5,
            semantic=False,
        )

    except Exception as exc:
        print(
            "[AI] similar problem search failed:",
            repr(exc)
        )

        # ----------------------------------------------------
        # 降级策略：
        # 直接根据知识点找历史题目
        # ----------------------------------------------------

        if not concept_ids:
            return []

        problems = (
            db.query(
                Problem,
                ProblemConcept
            )
            .join(
                ProblemConcept,
                Problem.id
                == ProblemConcept.problem_id
            )
            .filter(
                ProblemConcept.concept_id.in_(
                    concept_ids
                )
            )
            .order_by(
                ProblemConcept.importance.desc()
            )
            .limit(5)
            .all()
        )

        results = []

        for problem, relation in problems:

            results.append({
                "id": problem.id,
                "title": problem.title,
                "content": problem.content,
                "solution": problem.solution,
                "difficulty": problem.difficulty,
                "score": relation.importance or 0,
                "similarity": None,
                "reason": "基于相关知识点召回"
            })

        return results


# ============================================================
# Knowledge graph
# ============================================================

def build_knowledge_graph(
    db: Session,
    matched_concepts
):
    """
    根据当前问题匹配到的知识点，
    展开一层知识图谱。

    matched_concepts 的结构：

    [
        {
            "concept": Concept对象,
            "similarity": ...,
            "reason": ...
        }
    ]
    """

    graph_nodes = []
    graph_relations = []

    visited_concepts = set()
    relation_keys = set()

    # --------------------------------------------------------
    # 第一层：直接匹配知识点
    # --------------------------------------------------------

    for item in matched_concepts:

        concept = item["concept"]

        if concept.id in visited_concepts:
            continue

        graph_nodes.append({
            "id": concept.id,
            "name": concept.name,
            "type": concept.type,
            "description": concept.description,
            "field": concept.field,
            "level": concept.level
        })

        visited_concepts.add(
            concept.id
        )

    # --------------------------------------------------------
    # 第二层：展开关系
    # --------------------------------------------------------

    for item in matched_concepts:

        concept = item["concept"]

        relations = (
            db.query(ConceptRelation)
            .filter(
                (
                    (
                        ConceptRelation.source_concept_id
                        == concept.id
                    )
                    |
                    (
                        ConceptRelation.target_concept_id
                        == concept.id
                    )
                )
            )
            .all()
        )

        for relation in relations:

            source = (
                db.query(Concept)
                .filter(
                    Concept.id
                    == relation.source_concept_id
                )
                .first()
            )

            target = (
                db.query(Concept)
                .filter(
                    Concept.id
                    == relation.target_concept_id
                )
                .first()
            )

            if source is None or target is None:
                continue

            relation_key = (
                source.id,
                target.id,
                relation.relation
            )

            if relation_key in relation_keys:
                continue

            relation_keys.add(
                relation_key
            )

            # ----------------------------------------------
            # source node
            # ----------------------------------------------

            if source.id not in visited_concepts:

                graph_nodes.append({
                    "id": source.id,
                    "name": source.name,
                    "type": source.type,
                    "description": source.description,
                    "field": source.field,
                    "level": source.level
                })

                visited_concepts.add(
                    source.id
                )

            # ----------------------------------------------
            # target node
            # ----------------------------------------------

            if target.id not in visited_concepts:

                graph_nodes.append({
                    "id": target.id,
                    "name": target.name,
                    "type": target.type,
                    "description": target.description,
                    "field": target.field,
                    "level": target.level
                })

                visited_concepts.add(
                    target.id
                )

            # ----------------------------------------------
            # relation
            # ----------------------------------------------

            graph_relations.append({
                "source": {
                    "id": source.id,
                    "name": source.name
                },
                "target": {
                    "id": target.id,
                    "name": target.name
                },
                "relation": relation.relation,
                "weight": relation.weight
            })

    return graph_nodes, graph_relations


@router.post("/related-graph")
def get_related_graph(
    request: RelatedGraphRequest,
    db: Session = Depends(get_db),
):
    """从当前对话原始消息生成候选图谱，并保留消息出处。"""
    question = request.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空。")

    source_message_ids = []
    if request.conversation_id is not None:
        messages = db.query(ConversationMessage).filter(
            ConversationMessage.conversation_id == request.conversation_id,
            ConversationMessage.role.in_(["user", "assistant"]),
            ConversationMessage.status == "completed",
        ).order_by(ConversationMessage.id.asc()).all()
        if not messages:
            raise HTTPException(status_code=404, detail="对话不存在或没有可用于生成图谱的消息。")
        source_message_ids = [message.id for message in messages]
        transcript = "\n\n".join(
            f"{'用户' if message.role == 'user' else 'AI 助手'}（消息 {message.id}）：{message.content}"
            for message in messages
        )
        question = f"根据以下当前对话生成知识图谱：\n\n{transcript}"
        if request.question and request.question != "根据本次对话生成图谱":
            question += f"\n\n用户尚未发送的补充草稿：{request.question}"

    cached = (
        db.query(GraphCandidate)
        .filter(GraphCandidate.question == question, GraphCandidate.status != 'cancelled')
        .order_by(GraphCandidate.created_at.desc())
        .first()
    )
    if cached and cached.created_at and datetime.now(timezone.utc).replace(tzinfo=None) - cached.created_at < timedelta(hours=24):
        graph = json.loads(cached.graph_json)
        return graph_candidate_response(cached, graph, "已复用 24 小时内的 AI 图谱缓存。", db)

    return generate_ai_related_graph(db, question, request.conversation_id, source_message_ids)


def parse_ai_graph_json(raw: str):
    """解析普通文本通道中可能带有 Markdown 围栏的 JSON 图谱。"""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise json.JSONDecodeError("No JSON object found", text, 0)
    return json.loads(text[start:end + 1])


def graph_candidate_response(candidate: GraphCandidate, graph: dict, message: str, db: Session | None = None):
    evidence = []
    if db is not None:
        evidence = [
            {
                "id": item.id,
                "subject_type": item.subject_type,
                "subject_key": item.subject_key,
                "source_kind": item.source_kind,
                "context": json.loads(item.context_json or "null"),
                "source_message_id": item.source_message_id,
                "excerpt": item.excerpt,
                "review_status": item.review_status,
            }
            for item in db.query(GraphEvidence).filter(GraphEvidence.candidate_id == candidate.id).order_by(GraphEvidence.id.asc()).all()
        ]
    return {
        "candidate_id": candidate.id,
        "question": candidate.question,
        "conversation_id": candidate.conversation_id,
        "source_message_ids": json.loads(candidate.source_message_ids or "[]"),
        "evidence": evidence,
        "concepts": [
            {
                "id": node["id"],
                "name": node["name"],
                "type": node["type"],
                "similarity": 1.0,
                "source": node.get("source", "ai_generated"),
            }
            for node in graph.get("nodes", [])
        ],
        "knowledge_graph": graph,
        "message": message,
    }


def generate_ai_related_graph(db: Session, question: str, conversation_id: int | None = None, source_message_ids: list[int] | None = None):
    """由模型生成题目相关的临时知识图谱，并尽可能锚定到本地知识库。"""
    prompt = f"""为数学问题“{question}”生成学习知识图谱。只输出 JSON：
{{"nodes":[{{"id":"n1","name":"名称","type":"concept","description":"说明","field":"分支","level":1}}],"edges":[{{"source":"n1","target":"n2","relation":"prerequisite","weight":0.9}}]}}

给出 4-8 个中文节点和 3-12 条边。type 只能为 concept/theorem/property/method；
relation 只能为 prerequisite/supports/defines/property_of/uses/equivalent_to/generalizes/specializes。
边端点必须存在且不能自环。节点只保留解答该问题必须的定义、条件、定理或方法。"""

    try:
        raw = call_deepseek(
            messages=[
                {
                    "role": "system",
                    "content": "你是严谨的数学知识图谱构建器，只输出合法 JSON。",
                },
                {"role": "user", "content": prompt},
            ],
            max_retries=2,
            max_tokens=1600,
            timeout=45.0,
            # 图谱是结构化抽取任务，不需要消耗高强度推理预算；关闭默认
            # thinking 模式可避免 reasoning_content 挤占 JSON 正文。
            extra_body={"thinking": {"type": "disabled"}},
        )

        generated = parse_ai_graph_json(raw)
    except json.JSONDecodeError:
        # 某些推理轮次会在较长描述字段中截断。第二轮改用极简契约，
        # 仍完全由 AI 生成，只减少令牌与格式风险。
        compact_prompt = f"""为“{question}”输出一个数学知识图谱 JSON，不要解释：
{{"nodes":[{{"id":"n1","name":"概念","type":"concept"}}],"edges":[{{"source":"n1","target":"n2","relation":"uses","weight":0.9}}]}}
给 4-7 个节点和 3-10 条边。type 仅 concept/theorem/property/method；relation 仅 prerequisite/supports/defines/property_of/uses/equivalent_to/generalizes/specializes。"""
        try:
            raw = call_deepseek(
                messages=[
                    {"role": "system", "content": "你是数学知识图谱构建器，只输出完整合法 JSON。"},
                    {"role": "user", "content": compact_prompt},
                ],
                max_retries=2,
                max_tokens=1600,
                timeout=45.0,
                extra_body={"thinking": {"type": "disabled"}},
            )
            generated = parse_ai_graph_json(raw)
        except Exception as exc:
            print("[AI] compact related graph generation failed:", repr(exc))
            raise HTTPException(
                status_code=503,
                detail="DeepSeek 未能生成完整知识图谱，请稍后重试。",
            ) from exc
    except Exception as exc:
        print("[AI] related graph generation failed:", repr(exc))
        raise HTTPException(
            status_code=503,
            detail="DeepSeek 未能生成知识图谱，请稍后重试。",
        ) from exc

    valid_types = {"concept", "theorem", "property", "method"}
    generated_nodes = generated.get("nodes")
    if not isinstance(generated_nodes, list):
        raise HTTPException(status_code=502, detail="DeepSeek 返回的知识图谱格式无效。")

    database_concepts = db.query(Concept).all()
    by_normalized_name = {
        "".join((concept.name or "").lower().split()): concept
        for concept in database_concepts
    }
    by_normalized_name.update({
        "".join((alias.alias or "").lower().split()): concept
        for alias in db.query(ConceptAlias).all()
        for concept in database_concepts
        if concept.id == alias.concept_id
    })
    nodes = []
    node_id_map = {}
    used_ids = set()
    matched_concepts = []

    for index, node in enumerate(generated_nodes[:10], start=1):
        if not isinstance(node, dict):
            continue
        source_id = str(node.get("id", "")).strip()
        name = str(node.get("name", "")).strip()[:48]
        node_type = str(node.get("type", "concept")).strip().lower()
        if not source_id or not name or source_id in node_id_map or node_type not in valid_types:
            continue

        normalized_name = "".join(name.lower().split())
        local_concept = by_normalized_name.get(normalized_name)
        if local_concept is not None:
            graph_id = local_concept.id
            matched_concepts.append({
                "concept": local_concept,
                "similarity": 1.0,
                "reason": "AI 图谱节点与本地知识点同名。",
            })
            node_data = {
                "id": graph_id,
                "name": local_concept.name,
                "type": local_concept.type,
                "description": local_concept.description,
                "field": local_concept.field,
                "level": local_concept.level,
                "source": "knowledge_base",
            }
        else:
            graph_id = f"ai-{index}"
            node_data = {
                "id": graph_id,
                "name": name,
                "type": node_type,
                "description": str(node.get("description", "")).strip()[:160],
                "field": str(node.get("field", "数学")).strip()[:32] or "数学",
                "level": max(1, min(5, int(node.get("level", 1)) if str(node.get("level", "")).isdigit() else 1)),
                "source": "ai_generated",
            }

        if graph_id in used_ids:
            node_id_map[source_id] = graph_id
            continue
        used_ids.add(graph_id)
        node_id_map[source_id] = graph_id
        nodes.append(node_data)

    if len(nodes) < 2:
        raise HTTPException(status_code=502, detail="DeepSeek 未返回足够的有效知识点，请重试。")

    edges = []
    edge_keys = set()
    for edge in generated.get("edges", [])[:14]:
        if not isinstance(edge, dict):
            continue
        source = node_id_map.get(str(edge.get("source", "")).strip())
        target = node_id_map.get(str(edge.get("target", "")).strip())
        relation = normalize_relation(edge.get("relation"))
        if source is None or target is None or source == target or relation is None:
            continue
        edge_key = (source, target, relation)
        if edge_key in edge_keys:
            continue
        edge_keys.add(edge_key)
        try:
            weight = max(0.0, min(1.0, float(edge.get("weight", 0.8))))
        except (TypeError, ValueError):
            weight = 0.8
        edges.append({"source": source, "target": target, "relation": relation, "weight": weight})

    # 已知节点额外展开真实数据库关系，使 AI 结果与既有知识库连通。
    local_nodes, local_relations = build_knowledge_graph(db, matched_concepts)
    known_node_ids = {node["id"] for node in nodes}
    for local_node in local_nodes:
        if local_node["id"] not in known_node_ids and len(nodes) < 16:
            local_node["source"] = "knowledge_base"
            nodes.append(local_node)
            known_node_ids.add(local_node["id"])
    for relation in local_relations:
        edge_key = (relation["source"]["id"], relation["target"]["id"], relation["relation"])
        if edge_key not in edge_keys:
            edge_keys.add(edge_key)
            edges.append({
                "source": relation["source"]["id"],
                "target": relation["target"]["id"],
                "relation": relation["relation"],
                "weight": relation.get("weight", 1.0),
            })

    candidate = GraphCandidate(
        question=question,
        conversation_id=conversation_id,
        source_message_ids=json.dumps(source_message_ids or [], ensure_ascii=False),
        graph_json=json.dumps({"nodes": nodes, "edges": edges}, ensure_ascii=False),
        validation_json=json.dumps({"valid": True, "invalid_edges": []}, ensure_ascii=False),
        status="pending",
    )
    db.add(candidate)
    db.commit()
    record_candidate_event(db, candidate.id, "generated", {"node_count": len(nodes), "edge_count": len(edges)})
    db.commit()
    db.refresh(candidate)

    source_messages = []
    if conversation_id is not None:
        source_messages = db.query(ConversationMessage).filter(ConversationMessage.id.in_(source_message_ids or [])).order_by(ConversationMessage.id.asc()).all()
    for node in nodes:
        matches = [message for message in source_messages if node["name"].casefold() in message.content.casefold()]
        if matches:
            db.add(GraphEvidence(candidate_id=candidate.id, subject_type="node", subject_key=str(node["id"]), source_kind="conversation", source_message_id=matches[0].id, excerpt=matches[0].content[:600]))
        else:
            db.add(GraphEvidence(candidate_id=candidate.id, subject_type="node", subject_key=str(node["id"]), source_kind="ai_inferred", excerpt="模型从当前对话综合推断，未找到直接文本提及。"))
    node_names = {str(node["id"]): node["name"] for node in nodes}
    for edge in edges:
        source_name, target_name = node_names.get(str(edge["source"]), ""), node_names.get(str(edge["target"]), "")
        matches = [message for message in source_messages if source_name.casefold() in message.content.casefold() and target_name.casefold() in message.content.casefold()]
        subject_key = f"{edge['source']}->{edge['target']}:{edge['relation']}"
        if matches:
            db.add(GraphEvidence(candidate_id=candidate.id, subject_type="edge", subject_key=subject_key, source_kind="conversation", source_message_id=matches[0].id, excerpt=matches[0].content[:600]))
        else:
            db.add(GraphEvidence(candidate_id=candidate.id, subject_type="edge", subject_key=subject_key, source_kind="ai_inferred", excerpt="模型根据对话内容推断该关系，未找到同时直接提及两个节点的消息。"))
    db.commit()
    db.refresh(candidate)
    return graph_candidate_response(
        candidate,
        {"nodes": nodes, "edges": edges},
        "AI 已根据问题生成相关知识图谱。",
        db,
    )


@router.get("/graph-candidates")
def list_graph_candidates(
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    """分页查看候选图谱，供审核界面使用。"""
    allowed_statuses = {"pending", "validated", "rejected", "needs_review", "saved", "cancelled"}
    if status is not None and status not in allowed_statuses:
        raise HTTPException(status_code=400, detail="无效的候选图谱状态。")
    query = db.query(GraphCandidate)
    if status is not None:
        query = query.filter(GraphCandidate.status == status)
    total = query.count()
    candidates = query.order_by(GraphCandidate.created_at.desc()).offset(offset).limit(limit).all()
    items = []
    for candidate in candidates:
        graph = json.loads(candidate.graph_json)
        items.append({
            "id": candidate.id,
            "question": candidate.question,
            "status": candidate.status,
            "node_count": len(graph.get("nodes", [])),
            "edge_count": len(graph.get("edges", [])),
            "validation": json.loads(candidate.validation_json or "{}"),
            "created_at": candidate.created_at.isoformat() if candidate.created_at else None,
        })
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/graph-candidates/stats")
def graph_candidate_stats(db: Session = Depends(get_db)):
    """返回候选图谱各审核状态的数量。"""
    rows = db.query(GraphCandidate.status).all()
    counts = {status: 0 for status in {"pending", "validated", "rejected", "needs_review", "saved", "cancelled"}}
    for (status,) in rows:
        counts[status] = counts.get(status, 0) + 1
    return {"total": len(rows), "by_status": counts}


@router.post("/graph-candidates/batch-validate")
def batch_validate_graph_candidates(
    request: GraphCandidateBatchRequest,
    db: Session = Depends(get_db),
    _: bool = Depends(require_admin),
):
    """批量执行候选图谱校验，单条失败不会阻断其余候选。"""
    candidate_ids = list(dict.fromkeys(request.candidate_ids))[:50]
    results = []
    for candidate_id in candidate_ids:
        candidate = db.query(GraphCandidate).filter(GraphCandidate.id == candidate_id).first()
        if candidate is None:
            results.append({"candidate_id": candidate_id, "status": "missing", "error": "候选图谱不存在。"})
            continue
        try:
            result = validate_graph_candidate(candidate_id, db)
            results.append({"candidate_id": candidate_id, "status": result["status"], "validation": result["validation"]})
        except HTTPException as exc:
            results.append({"candidate_id": candidate_id, "status": candidate.status, "error": exc.detail})
    summary = {}
    for result in results:
        summary[result["status"]] = summary.get(result["status"], 0) + 1
    return {"results": results, "summary": summary}


@router.post("/graph-candidates/batch-save-preview")
def batch_save_preview(
    request: GraphCandidateBatchRequest,
    db: Session = Depends(get_db),
    _: bool = Depends(require_admin),
):
    """预览批量保存将新增、替换或跳过的概念和关系。"""
    candidate_ids = list(dict.fromkeys(request.candidate_ids))[:50]
    preview = []
    for candidate_id in candidate_ids:
        candidate = db.query(GraphCandidate).filter(GraphCandidate.id == candidate_id).first()
        if candidate is None:
            preview.append({"candidate_id": candidate_id, "status": "missing"})
            continue
        if candidate.status != "validated":
            preview.append({"candidate_id": candidate_id, "status": "not_validated"})
            continue
        graph = json.loads(candidate.graph_json)
        names = {str(node.get("name", "")).strip() for node in graph.get("nodes", []) if node.get("name")}
        existing_names = {name for (name,) in db.query(Concept.name).filter(Concept.name.in_(names)).all()}
        node_ids = {node.get("id"): node.get("name", "").strip() for node in graph.get("nodes", [])}
        relation_counts = {"new": 0, "replace": 0, "skip": 0}
        for edge in graph.get("edges", []):
            source = db.query(Concept).filter(Concept.name == node_ids.get(edge.get("source"))).first()
            target = db.query(Concept).filter(Concept.name == node_ids.get(edge.get("target"))).first()
            relation = normalize_relation(edge.get("relation"))
            if source is None or target is None or relation is None or source.id == target.id:
                relation_counts["new"] += 1
                continue
            existing = db.query(ConceptRelation).filter_by(source_concept_id=source.id, target_concept_id=target.id).all()
            if not existing:
                relation_counts["new"] += 1
            elif any(normalize_relation(item.relation) == relation for item in existing):
                relation_counts["skip"] += 1
            elif RELATION_PRIORITY.get(relation, 0) > max(RELATION_PRIORITY.get(normalize_relation(item.relation), 0) for item in existing):
                relation_counts["replace"] += 1
            else:
                relation_counts["skip"] += 1
        preview.append({"candidate_id": candidate.id, "status": "validated", "new_concepts": len(names - existing_names), "existing_concepts": len(existing_names), "relations": relation_counts})
    return {"items": preview, "summary": {"candidates": len(preview), "new_concepts": sum(item.get("new_concepts", 0) for item in preview), "new_relations": sum(item.get("relations", {}).get("new", 0) for item in preview)}}


@router.post("/graph-candidates/batch-save")
def batch_save_graph_candidates(
    request: GraphCandidateBatchRequest,
    db: Session = Depends(get_db),
):
    """批量幂等保存已通过校验的候选图谱。"""
    candidate_ids = list(dict.fromkeys(request.candidate_ids))[:50]
    results = []
    for candidate_id in candidate_ids:
        try:
            results.append(save_graph_candidate(candidate_id, db))
        except HTTPException as exc:
            results.append({"candidate_id": candidate_id, "status": "skipped", "error": exc.detail})
    summary = {"created_concepts": sum(item.get("created_concepts", 0) for item in results), "created_relations": sum(item.get("created_relations", 0) for item in results)}
    return {"results": results, "summary": summary}


@router.get("/graph-candidates/{candidate_id}/events")
def get_graph_candidate_events(candidate_id: int, db: Session = Depends(get_db)):
    candidate = db.query(GraphCandidate).filter(GraphCandidate.id == candidate_id).first()
    if candidate is None:
        raise HTTPException(status_code=404, detail="候选图谱不存在。")
    events = db.query(GraphCandidateEvent).filter(GraphCandidateEvent.candidate_id == candidate_id).order_by(GraphCandidateEvent.created_at.asc(), GraphCandidateEvent.id.asc()).all()
    return {"candidate_id": candidate_id, "events": [{"id": event.id, "action": event.action, "detail": json.loads(event.detail_json or "{}"), "created_at": event.created_at.isoformat() if event.created_at else None} for event in events]}


@router.get("/graph-candidates/{candidate_id}")
def get_graph_candidate(candidate_id: int, db: Session = Depends(get_db)):
    candidate = db.query(GraphCandidate).filter(GraphCandidate.id == candidate_id).first()
    if candidate is None:
        raise HTTPException(status_code=404, detail="候选图谱不存在。")
    return {
        "id": candidate.id,
        "question": candidate.question,
        "conversation_id": candidate.conversation_id,
        "source_message_ids": json.loads(candidate.source_message_ids or "[]"),
        "status": candidate.status,
        "validation": json.loads(candidate.validation_json or "{}"),
        "knowledge_graph": json.loads(candidate.graph_json),
        "evidence": [
            {
                "id": item.id,
                "subject_type": item.subject_type,
                "subject_key": item.subject_key,
                "source_kind": item.source_kind,
                "context": json.loads(item.context_json or "null"),
                "source_message_id": item.source_message_id,
                "excerpt": item.excerpt,
                "review_status": item.review_status,
            }
            for item in db.query(GraphEvidence).filter(GraphEvidence.candidate_id == candidate.id).order_by(GraphEvidence.id.asc()).all()
        ],
        "created_at": candidate.created_at.isoformat() if candidate.created_at else None,
    }


@router.post('/graph-candidates/{candidate_id}/cancel')
def cancel_graph_candidate(candidate_id: int, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    candidate = db.get(GraphCandidate, candidate_id)
    if not candidate:
        raise HTTPException(404, detail='候选图谱不存在。')
    if candidate.status == 'saved':
        raise HTTPException(409, detail='已写入知识库的图谱不能作为草稿取消。')
    if candidate.status != 'cancelled':
        record_candidate_event(db, candidate_id, 'cancelled', {'previous_status': candidate.status})
        candidate.status = 'cancelled'
        db.commit()
    return {'candidate_id': candidate_id, 'status': 'cancelled'}


@router.post('/graph-candidates/{candidate_id}/restore')
def restore_graph_candidate(candidate_id: int, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    candidate = db.get(GraphCandidate, candidate_id)
    if not candidate:
        raise HTTPException(404, detail='候选图谱不存在。')
    if candidate.status != 'cancelled':
        raise HTTPException(409, detail='该候选图谱并未取消。')
    candidate.status = 'pending'
    candidate.validation_json = json.dumps({'valid': False, 'reason': '候选已恢复，请重新校验。'}, ensure_ascii=False)
    record_candidate_event(db, candidate_id, 'restored')
    db.commit()
    return {'candidate_id': candidate_id, 'status': 'pending'}


def textbook_evidence_subjects(graph: dict) -> set[tuple[str, str]]:
    return ({('node', str(node['id'])) for node in graph.get('nodes', [])}
            | {('edge', f"{edge['source']}->{edge['target']}:{edge['relation']}") for edge in graph.get('edges', [])})


@router.post('/graph-candidates/{candidate_id}/textbook-evidence')
def review_textbook_evidence(candidate_id: int, payload: TextbookEvidenceReview, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    candidate = db.get(GraphCandidate, candidate_id)
    if not candidate:
        raise HTTPException(404, detail='候选图谱不存在。')
    if candidate.status in {'saved', 'cancelled'}:
        raise HTTPException(409, detail='已保存或已取消的图谱不能修改来源证据。')
    graph = json.loads(candidate.graph_json)
    subject = (payload.subject_type, payload.subject_key)
    if subject not in textbook_evidence_subjects(graph):
        raise HTTPException(422, detail='节点或关系不在当前候选图谱中。')
    items = db.query(GraphEvidence).filter_by(candidate_id=candidate_id).all()
    textbook_items = [item for item in items if (json.loads(item.context_json or 'null') or {}).get('reading_context', {}).get('document_id')]
    if not textbook_items:
        raise HTTPException(422, detail='该候选图谱没有教材阅读快照。')
    page = payload.page
    passage = payload.excerpt.strip()
    if len(passage) < 5:
        raise HTTPException(422, detail='请填写至少 5 个字符的原文摘录。')
    matches = [(saved_context, entry) for evidence in textbook_items
               for saved_context in [json.loads(evidence.context_json)]
               for entry in saved_context['reading_context'].get('sources', [])
               if entry.get('page_start', 0) <= page <= (entry.get('page_end') or entry.get('page_start', 0)) and passage in entry.get('content', '')]
    if not matches:
        raise HTTPException(422, detail='摘录未出现在所选 PDF 页的保存文字中；请回到原页核对后再提交。')
    context, source = matches[0]
    snapshot = context['reading_context']
    item = next((entry for entry in items if (entry.subject_type, entry.subject_key) == subject), None)
    if item is None:
        item = GraphEvidence(candidate_id=candidate_id, subject_type=payload.subject_type, subject_key=payload.subject_key, source_kind='textbook_verified')
        db.add(item)
    item.source_kind = 'textbook_verified'
    item.source_message_id = None
    item.review_status = 'verified'
    item.excerpt = passage
    item.context_json = json.dumps({**context, 'reading_context': snapshot, 'source_page': page, 'source_chunk_id': source['chunk_id'], 'source_hash': source['content_hash']}, ensure_ascii=False)
    record_candidate_event(db, candidate_id, 'evidence_verified', {'subject_type': payload.subject_type, 'subject_key': payload.subject_key, 'page': page})
    db.commit()
    return {'id': item.id, 'subject_type': item.subject_type, 'subject_key': item.subject_key, 'page': page, 'review_status': item.review_status}


@router.put("/graph-candidates/{candidate_id}")
def update_graph_candidate(
    candidate_id: int,
    request: GraphCandidateUpdateRequest,
    db: Session = Depends(get_db),
    _: bool = Depends(require_admin),
):
    """保存审核者对候选图谱的修改，并强制重新校验。"""
    candidate = db.query(GraphCandidate).filter(GraphCandidate.id == candidate_id).first()
    if candidate is None:
        raise HTTPException(status_code=404, detail="候选图谱不存在。")
    if candidate.status == 'cancelled':
        raise HTTPException(status_code=409, detail='候选已取消，请先恢复。')
    graph = request.graph
    nodes = graph.get("nodes")
    edges = graph.get("edges")
    if not isinstance(nodes, list) or not isinstance(edges, list) or len(nodes) < 2:
        raise HTTPException(status_code=422, detail="图谱至少需要两个节点和合法的 nodes/edges 数组。")

    node_ids = set()
    clean_nodes = []
    for node in nodes[:16]:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("id", "")).strip()
        name = str(node.get("name", "")).strip()[:48]
        node_type = str(node.get("type", "concept")).strip().lower()
        if not node_id or not name or node_id in node_ids or node_type not in {"concept", "theorem", "property", "method"}:
            raise HTTPException(status_code=422, detail="节点 ID、名称或类型不合法。")
        node_ids.add(node_id)
        clean_nodes.append({
            "id": node_id,
            "name": name,
            "type": node_type,
            "description": str(node.get("description", "")).strip()[:160],
            "field": str(node.get("field", "数学")).strip()[:32] or "数学",
            "level": max(1, min(5, int(node.get("level", 1)) if str(node.get("level", "")).isdigit() else 1)),
            "source": node.get("source", "human_review"),
        })
    if len(clean_nodes) < 2:
        raise HTTPException(status_code=422, detail="图谱至少需要两个有效节点。")

    clean_edges = []
    seen_edges = set()
    for edge in edges[:24]:
        if not isinstance(edge, dict):
            continue
        source = str(edge.get("source", "")).strip()
        target = str(edge.get("target", "")).strip()
        relation = normalize_relation(edge.get("relation"))
        if source not in node_ids or target not in node_ids or source == target or relation is None:
            raise HTTPException(status_code=422, detail="边端点、自环或关系类型不合法。")
        key = (source, target, relation)
        if key in seen_edges:
            continue
        seen_edges.add(key)
        try:
            weight = max(0.0, min(1.0, float(edge.get("weight", 0.8))))
        except (TypeError, ValueError):
            weight = 0.8
        clean_edges.append({"source": source, "target": target, "relation": relation, "weight": weight})

    old_graph = json.loads(candidate.graph_json)
    old_nodes = {str(node.get('id')): node for node in old_graph.get('nodes', [])}
    new_nodes = {str(node['id']): node for node in clean_nodes}
    semantic_defaults = {'name': '', 'type': 'concept', 'description': '', 'field': '数学', 'level': 1}
    changed_nodes = {node_id for node_id, node in new_nodes.items() if node_id not in old_nodes or any(str(node.get(key, default)) != str(old_nodes[node_id].get(key, default)) for key, default in semantic_defaults.items())}
    old_edges = {(str(edge.get('source')), str(edge.get('target')), str(edge.get('relation'))) for edge in old_graph.get('edges', [])}
    new_edges = {(edge['source'], edge['target'], edge['relation']) for edge in clean_edges}
    candidate.graph_json = json.dumps({"nodes": clean_nodes, "edges": clean_edges}, ensure_ascii=False)
    candidate.validation_json = json.dumps({"valid": False, "reason": "图谱已修改，需要重新进行 AI 语义校验。"}, ensure_ascii=False)
    candidate.status = "pending"
    for evidence in db.query(GraphEvidence).filter_by(candidate_id=candidate.id).all():
        if evidence.source_kind == 'textbook_verified':
            if evidence.subject_type == 'node' and evidence.subject_key in new_nodes and evidence.subject_key not in changed_nodes:
                continue
            if evidence.subject_type == 'edge':
                edge_key = next((edge for edge in old_edges if f'{edge[0]}->{edge[1]}:{edge[2]}' == evidence.subject_key), None)
                if edge_key in new_edges and edge_key[0] not in changed_nodes and edge_key[1] not in changed_nodes:
                    continue
            evidence.review_status = 'unreviewed'
            evidence.source_kind = 'course_message'
    record_candidate_event(db, candidate.id, "edited", {"node_count": len(clean_nodes), "edge_count": len(clean_edges)})
    db.commit()
    return {
        "candidate_id": candidate.id,
        "status": candidate.status,
        "knowledge_graph": json.loads(candidate.graph_json),
        "message": "图谱修改已保存，请重新执行 AI 校验。",
    }


@router.post("/graph-candidates/{candidate_id}/validate")
def validate_graph_candidate(candidate_id: int, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    candidate = db.query(GraphCandidate).filter(GraphCandidate.id == candidate_id).first()
    if candidate is None:
        raise HTTPException(status_code=404, detail="候选图谱不存在。")
    if candidate.status == 'cancelled':
        raise HTTPException(status_code=409, detail='候选已取消，请先恢复。')
    graph = json.loads(candidate.graph_json)
    node_ids = {node.get("id") for node in graph.get("nodes", [])}
    invalid_edges = []
    for index, edge in enumerate(graph.get("edges", [])):
        relation = normalize_relation(edge.get("relation"))
        if edge.get("source") not in node_ids or edge.get("target") not in node_ids:
            invalid_edges.append({"index": index, "reason": "边端点不存在"})
        elif edge.get("source") == edge.get("target") or relation is None:
            invalid_edges.append({"index": index, "reason": "自环或非法关系"})

    validation = {"valid": not invalid_edges and len(graph.get("nodes", [])) >= 2, "invalid_edges": invalid_edges}
    if validation["valid"]:
        try:
            semantic = validate_graph_semantics(graph)
            validation.update({
                "semantic_valid": semantic["valid"],
                "confidence": semantic["confidence"],
                "semantic_issues": semantic["issues"],
                "provider_diagnostics": semantic.get("provider_diagnostics", {}),
            })
            validation["valid"] = validation["valid"] and semantic["valid"] and semantic["confidence"] >= 0.80
            if not validation["valid"]:
                validation["invalid_edges"].extend(semantic["invalid_edges"])
        except Exception as exc:
            print("[AI] graph semantic validation failed:", repr(exc))
            error_text = str(exc)
            error_lower = error_text.lower()
            if "超时" in error_text.lower() or "timeout" in error_lower:
                failure_kind = "timeout"
            elif "空响应" in error_text or "content_length=0" in error_text or "empty response" in error_text.lower():
                failure_kind = "empty_response"
            elif any(marker in error_lower for marker in ("refusal", "拒答", "content filter", "safety")):
                failure_kind = "refusal"
            elif "json" in error_text.lower() or "解析" in error_text:
                failure_kind = "invalid_json"
            else:
                failure_kind = "provider_error"
            # Provider 空响应、截断或余额耗尽时使用本地确定性检查兜底。
            # 返回值明确标记为 fallback_local，不冒充模型语义校验。
            quota_exhausted = "insufficient balance" in error_lower or "error code: 402" in error_lower
            if quota_exhausted:
                failure_kind = "quota_exhausted"
            if "deepseek" in error_lower or "content_length=0" in error_lower or quota_exhausted:
                fallback = validate_graph_structure_locally(graph)
                if fallback["valid"]:
                    validation.update({
                        "semantic_valid": None,
                        "confidence": None,
                        "semantic_issues": ["AI 服务暂时无响应，已完成本地结构校验"],
                        "invalid_edges": fallback["invalid_edges"],
                        "semantic_status": "fallback_local",
                        "provider_diagnostics": {"failure_kind": failure_kind, "error": error_text[:500]},
                    })
                    validation["valid"] = True
                    candidate.validation_json = json.dumps(validation, ensure_ascii=False)
                    candidate.status = "validated"
                    record_candidate_event(db, candidate.id, "validated", {**validation, "mode": "fallback_local"})
                    db.commit()
                    return {"candidate_id": candidate.id, "status": candidate.status, "validation": validation}
            candidate.validation_json = json.dumps({
                **validation,
                "semantic_valid": False,
                "confidence": 0.0,
                "semantic_status": "incomplete",
                "semantic_issues": ["AI 语义校验未完成，请重试"],
                "provider_diagnostics": {"failure_kind": failure_kind, "error": error_text[:500]},
            }, ensure_ascii=False)
            candidate.status = "needs_review"
            record_candidate_event(db, candidate.id, "validation_failed", {"failure_kind": failure_kind, "error": error_text[:500]})
            db.commit()
            raise HTTPException(status_code=503, detail="AI 数学语义校验暂时不可用，请稍后重试。") from exc

    candidate.validation_json = json.dumps(validation, ensure_ascii=False)
    candidate.status = "validated" if validation["valid"] else "rejected"
    record_candidate_event(db, candidate.id, "validated" if validation["valid"] else "rejected", validation)
    db.commit()
    return {"candidate_id": candidate.id, "status": candidate.status, "validation": validation}


def validate_graph_structure_locally(graph: dict):
    """不依赖模型的快速安全检查，只负责拦截明显非法图谱。"""
    nodes = graph.get("nodes", [])
    node_ids = {str(node.get("id")) for node in nodes if node.get("id") is not None}
    allowed_relations = {"prerequisite", "supports", "defines", "property_of", "uses", "equivalent_to", "generalizes", "specializes"}
    invalid_edges = []
    for index, edge in enumerate(graph.get("edges", [])):
        relation = normalize_relation(edge.get("relation"))
        source, target = str(edge.get("source")), str(edge.get("target"))
        if source not in node_ids or target not in node_ids:
            invalid_edges.append({"index": index, "reason": "边端点不存在"})
        elif source == target:
            invalid_edges.append({"index": index, "reason": "关系不能自环"})
        elif relation not in allowed_relations:
            invalid_edges.append({"index": index, "reason": "关系类型非法"})
    return {"valid": len(nodes) >= 2 and not invalid_edges, "invalid_edges": invalid_edges}


def validate_graph_semantics(graph: dict):
    """用短 JSON 契约快速判断图谱是否存在明确的数学错误。"""
    nodes = {str(node.get("id")): node.get("name", "") for node in graph.get("nodes", [])}
    edges = [
        {
            "index": index,
            "source": nodes.get(str(edge.get("source")), ""),
            "target": nodes.get(str(edge.get("target")), ""),
            "relation": edge.get("relation"),
        }
        for index, edge in enumerate(graph.get("edges", []))
    ]
    prompt = f"""快速审核数学知识图谱。只检查明显错误，不解释推理。
通过条件：节点和关系在数学上基本成立；无法确定时通过，避免误杀。
失败条件：明显方向相反、关系类型错误、节点不存在或关系自相矛盾。
只返回一行 JSON，禁止 Markdown 和额外文字：
{{"valid":true,"confidence":0.9,"issues":[],"invalid_edges":[]}}
confidence 取 0.80-1.00；只有明确错误才低于 0.80。
invalid_edges 只列明确错误的边索引，最多 3 条，每条为 {{"index":整数,"reason":"不超过20字"}}。
节点：{json.dumps(nodes, ensure_ascii=False, separators=(',', ':'))}
关系：{json.dumps(edges, ensure_ascii=False, separators=(',', ':'))}"""
    raw = call_deepseek(
        messages=[
            {"role": "system", "content": "你是快速数学图谱审校器。只输出一行合法 JSON，不要解释。"},
            {"role": "user", "content": prompt},
        ],
        response_format={"type": "json_object"},
        max_retries=1,
        max_tokens=500,
        timeout=min(12.0, primary_timeout),
        extra_body={"thinking": {"type": "disabled"}},
        return_metadata=True,
    )
    diagnostics = raw.get("diagnostics", {}) if isinstance(raw, dict) else {}
    try:
        result = parse_ai_graph_json(raw.get("content", "") if isinstance(raw, dict) else raw)
    except Exception as exc:
        raise RuntimeError(f"invalid_json: {exc}") from exc
    try:
        confidence = max(0.0, min(1.0, float(result.get("confidence", 0.0))))
    except (TypeError, ValueError):
        confidence = 0.0
    invalid_edges = result.get("invalid_edges", [])
    if not isinstance(invalid_edges, list):
        invalid_edges = []
    return {
        "valid": bool(result.get("valid", False)),
        "confidence": confidence,
        "issues": result.get("issues", []) if isinstance(result.get("issues", []), list) else [],
        "invalid_edges": invalid_edges,
        "provider_diagnostics": diagnostics,
    }


@router.post("/graph-candidates/{candidate_id}/save")
def save_graph_candidate(candidate_id: int, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    candidate = db.query(GraphCandidate).filter(GraphCandidate.id == candidate_id).first()
    if candidate is None:
        raise HTTPException(status_code=404, detail="候选图谱不存在。")
    if candidate.status == "saved":
        return {"candidate_id": candidate.id, "status": "saved", "created_concepts": 0, "created_relations": 0}
    validation = json.loads(candidate.validation_json or "{}")
    if candidate.status != "validated" or not validation.get("valid"):
        raise HTTPException(status_code=409, detail="候选图谱尚未通过校验。")

    graph = json.loads(candidate.graph_json)
    evidence = db.query(GraphEvidence).filter_by(candidate_id=candidate_id).all()
    if (candidate.question or '').startswith('教材伴读 #') or any((json.loads(item.context_json or 'null') or {}).get('reading_context', {}).get('document_id') for item in evidence):
        verified = {(item.subject_type, item.subject_key) for item in evidence if item.source_kind == 'textbook_verified' and item.review_status == 'verified'}
        missing = textbook_evidence_subjects(graph) - verified
        if missing:
            raise HTTPException(409, detail=f'仍有 {len(missing)} 个节点或关系缺少已核对的教材原文摘录，请先完成出处核对。')
    id_map = {}
    created_concepts = 0
    for node in graph.get("nodes", []):
        name = str(node.get("name", "")).strip()
        if not name:
            continue
        concept = db.query(Concept).filter(Concept.name == name).first()
        if concept is None:
            concept = Concept(name=name, type=node.get("type", "concept"), description=node.get("description", ""), field=node.get("field", "数学"), level=node.get("level", 1))
            db.add(concept)
            db.flush()
            created_concepts += 1
        id_map[node.get("id")] = concept.id

    created_relations = 0
    relation_conflicts = []
    for edge in graph.get("edges", []):
        source_id, target_id = id_map.get(edge.get("source")), id_map.get(edge.get("target"))
        relation = normalize_relation(edge.get("relation"))
        if source_id is None or target_id is None or relation is None or source_id == target_id:
            continue
        try:
            weight = max(0.0, min(1.0, float(edge.get("weight", 0.8))))
        except (TypeError, ValueError):
            weight = 0.8
        existing_relations = db.query(ConceptRelation).filter_by(source_concept_id=source_id, target_concept_id=target_id).all()
        same_relation = next((item for item in existing_relations if normalize_relation(item.relation) == relation), None)
        if same_relation is not None:
            same_relation.weight = max(float(same_relation.weight or 0.0), weight)
            continue
        new_priority = RELATION_PRIORITY.get(relation, 0)
        old_priorities = [RELATION_PRIORITY.get(normalize_relation(item.relation), 0) for item in existing_relations]
        if old_priorities and new_priority <= max(old_priorities):
            relation_conflicts.append({"source": source_id, "target": target_id, "new_relation": relation, "old_relations": [item.relation for item in existing_relations], "action": "skipped", "new_priority": new_priority, "old_priority": max(old_priorities)})
            continue
        if old_priorities:
            relation_conflicts.append({"source": source_id, "target": target_id, "new_relation": relation, "old_relations": [item.relation for item in existing_relations], "action": "replaced", "new_priority": new_priority, "old_priority": max(old_priorities)})
        for existing in existing_relations:
            db.delete(existing)
        db.add(ConceptRelation(source_concept_id=source_id, target_concept_id=target_id, relation=relation, weight=weight))
        created_relations += 1
    candidate.status = "saved"
    for conflict in relation_conflicts:
        record_candidate_event(db, candidate.id, "relation_conflict", conflict)
    record_candidate_event(db, candidate.id, "saved", {"created_concepts": created_concepts, "created_relations": created_relations, "relation_conflicts": len(relation_conflicts)})
    db.commit()
    invalidate_answer_cache()
    return {"candidate_id": candidate.id, "status": candidate.status, "created_concepts": created_concepts, "created_relations": created_relations}


# ============================================================
# Historical problems
# ============================================================

def get_historical_problems(
    db: Session,
    matched_concepts,
    limit: int = 10
):
    """
    根据知识点召回历史题目。

    一个题目可能关联多个知识点。
    """

    historical_problems = {}
    total_matched_concepts = len({item["concept"].id for item in matched_concepts})
    similarity_by_concept = {}
    for item in matched_concepts:
        try:
            similarity = float(item.get("similarity") or 0.0)
        except (TypeError, ValueError):
            similarity = 0.0
        similarity_by_concept[item["concept"].id] = max(0.0, min(1.0, similarity))

    for item in matched_concepts:

        concept = item["concept"]

        problem_relations = (
            db.query(ProblemConcept)
            .filter(
                ProblemConcept.concept_id
                == concept.id
            )
            .all()
        )

        for relation in problem_relations:

            problem = (
                db.query(Problem)
                .filter(
                    Problem.id
                    == relation.problem_id
                )
                .first()
            )

            if problem is None:
                continue

            importance = (
                relation.importance
                if relation.importance is not None
                else 0
            )

            if problem.id not in historical_problems:

                historical_problems[
                    problem.id
                ] = {
                    "id": problem.id,
                    "title": problem.title,
                    "content": problem.content,
                    "solution": problem.solution,
                    "difficulty": problem.difficulty,
                    "importance": importance,
                    "matched_concepts": []
                }

            else:

                # 一个题目如果关联多个知识点，
                # 使用最高的重要程度

                historical_problems[
                    problem.id
                ]["importance"] = max(
                    historical_problems[
                        problem.id
                    ]["importance"],
                    importance
                )

            matches = historical_problems[problem.id]["matched_concepts"]
            existing = next(
                (match for match in matches if match["concept_id"] == concept.id),
                None,
            )
            if existing is None:
                matches.append({
                    "concept_id": concept.id,
                    "concept_name": concept.name,
                    "importance": importance,
                    "similarity": similarity_by_concept.get(concept.id, 0.0),
                })
            else:
                existing["importance"] = max(existing["importance"], importance)

    for problem in historical_problems.values():
        matches = problem["matched_concepts"]
        matched_count = len(matches)
        coverage = matched_count / total_matched_concepts if total_matched_concepts else 0.0
        similarities = [match["similarity"] for match in matches]
        problem["coverage"] = round(coverage, 4)
        problem["score"] = round(
            max(similarities, default=0.0) * 0.45
            + coverage * 0.30
            + problem["importance"] * 0.15
            + (sum(similarities) / len(similarities) if similarities else 0.0) * 0.10,
            4,
        )

    # --------------------------------------------------------
    # 按综合相关程度排序
    # --------------------------------------------------------

    problems = sorted(
        historical_problems.values(),
        key=lambda item: (item["score"], item["importance"], item["id"]),
        reverse=True
    )

    return problems[:limit]


# ============================================================
# Format historical problems
# ============================================================

def format_historical_problems(
    problems,
    max_items: int = 8,
    max_content_length: int = 1500,
    max_solution_length: int = 2500,
):
    """
    将历史题目压缩成 Prompt。

    防止历史数据过多导致：
    - Prompt 太长
    - API 响应慢
    - connection closed
    """

    if not problems:
        return "暂无相关历史题目。"

    text_parts = []

    for problem in problems[:max_items]:

        content = problem.get(
            "content"
        ) or ""

        solution = problem.get(
            "solution"
        ) or ""

        content = content[
            :max_content_length
        ]

        solution = solution[
            :max_solution_length
        ]

        matched_names = ", ".join(
            item["concept_name"]
            for item in problem.get(
                "matched_concepts",
                []
            )
        )

        text_parts.append(
            f"""
题目 ID：
{problem["id"]}

题目：
{problem["title"]}

题目内容：
{content}

已有解答：
{solution}

难度：
{problem["difficulty"]}

知识点重要程度：
{problem["importance"]}

相关知识点：
{matched_names}

------------------------------
"""
        )

    return "\n".join(
        text_parts
    )


def retrieve_audited_sources(
    db: Session,
    question: str,
    matched_concepts: list[dict],
    limit: int = 8,
    include_unreviewed: bool = False,
    pinned_chunk_ids: list[int] | None = None,
) -> list[dict]:
    """Return approved textbook chunks by default; optionally include user-opted unreviewed drafts and pinned chunks."""
    from app.models.study_note import StudyNote  # noqa: F401
    results: list[dict] = []
    seen_ids: set[int] = set()

    def serialize_chunk(chunk, document, pinned: bool = False) -> dict:
        return {
            "chunk_id": chunk.id,
            "document_id": document.id,
            "document_title": document.title,
            "course": document.course,
            "chapter": document.chapter,
            "page_start": chunk.page_start,
            "page_end": chunk.page_end,
            "heading": chunk.heading,
            "chunk_type": chunk.chunk_type,
            "review_status": chunk.review_status,
            "document_review_status": document.review_status,
            "pinned": pinned,
            "content": chunk.content,
        }

    # 1. User-explicitly pinned chunks always come first
    if pinned_chunk_ids:
        pinned_rows = db.query(KnowledgeChunk, KnowledgeDocument).join(
            KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id
        ).filter(KnowledgeChunk.id.in_(pinned_chunk_ids)).all()
        by_id = {chunk.id: (chunk, doc) for chunk, doc in pinned_rows}
        for cid in pinned_chunk_ids:
            if cid in by_id and cid not in seen_ids:
                chunk, doc = by_id[cid]
                if (chunk.content or "").strip():
                    results.append(serialize_chunk(chunk, doc, pinned=True))
                    seen_ids.add(cid)

    remaining = max(0, limit - len(results))
    if remaining == 0:
        return results

    concept_ids = [item["concept"].id for item in matched_concepts if item.get("concept")]
    terms = [item["concept"].name for item in matched_concepts if item.get("concept") and item["concept"].name]
    textbook_names = {"直接证明法": "直接法", "数学归纳法": "归纳法", "逆反命题": "对位证明法"}
    terms += [textbook_names[term] for term in list(terms) if term in textbook_names]
    if not terms:
        terms = [term for term in re.split(r"[\s，。！？、：；,.;:!?]+", question.strip()) if 2 <= len(term) <= 30][:6]
    conditions = [KnowledgeChunk.concept_id.in_(concept_ids)] if concept_ids else []
    if terms:
        keyword_match = or_(*[or_(KnowledgeChunk.content.ilike(f"%{term}%"), KnowledgeChunk.heading.ilike(f"%{term}%")) for term in terms])
        conditions.append(and_(KnowledgeChunk.concept_id.is_(None), keyword_match))
    if not conditions:
        return results

    # 2. Strictly approved sources first
    approved_query = db.query(KnowledgeChunk, KnowledgeDocument).join(
        KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id
    ).filter(
        KnowledgeChunk.review_status == "approved",
        KnowledgeDocument.review_status == "approved",
        or_(*conditions),
    )
    if seen_ids:
        approved_query = approved_query.filter(~KnowledgeChunk.id.in_(seen_ids))
    for chunk, doc in approved_query.order_by(KnowledgeChunk.page_start.asc(), KnowledgeChunk.id.asc()).limit(remaining).all():
        results.append(serialize_chunk(chunk, doc, pinned=False))
        seen_ids.add(chunk.id)

    # 3. Optional unreviewed draft chunks (only when user explicitly opts in)
    remaining = max(0, limit - len(results))
    if include_unreviewed and remaining > 0 and terms:
        kw_match = or_(*[or_(KnowledgeChunk.content.ilike(f"%{term}%"), KnowledgeChunk.heading.ilike(f"%{term}%")) for term in terms])
        draft_query = db.query(KnowledgeChunk, KnowledgeDocument).join(
            KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id
        ).filter(
            KnowledgeChunk.review_status != "rejected",
            kw_match,
        )
        if seen_ids:
            draft_query = draft_query.filter(~KnowledgeChunk.id.in_(seen_ids))
        candidates = draft_query.limit(40).all()
        lower_terms = [t.casefold() for t in terms]
        scored = []
        for chunk, doc in candidates:
            body = (chunk.content or "").strip()
            if not body:
                continue
            hay = f"{chunk.heading or ''} {body}".casefold()
            score = sum(hay.count(t) for t in lower_terms)
            if chunk.review_status == "approved":
                score += 100
            scored.append((score, chunk.page_start or 0, chunk.id, chunk, doc))
        scored.sort(key=lambda x: (-x[0], x[1], x[2]))
        for _, _, _, chunk, doc in scored[:remaining]:
            results.append(serialize_chunk(chunk, doc, pinned=False))
            seen_ids.add(chunk.id)

    return results


def retrieve_study_notes(
    db: Session,
    question: str,
    matched_concepts: list[dict],
    pinned_note_ids: list[int] | None = None,
    limit: int = 4,
) -> list[dict]:
    """Retrieve pinned or keyword-matched non-archived study notes as optional personal context."""
    from app.models.study_note import StudyNote
    results: list[dict] = []
    seen: set[int] = set()
    if pinned_note_ids:
        notes = db.query(StudyNote).filter(StudyNote.id.in_(pinned_note_ids)).all()
        by_id = {n.id: n for n in notes}
        for nid in pinned_note_ids:
            note = by_id.get(nid)
            if note and nid not in seen:
                results.append({"id": note.id, "title": note.title, "course": note.course, "content": note.content[:1200], "pinned": True})
                seen.add(nid)
    remaining = max(0, limit - len(results))
    if remaining <= 0:
        return results
    terms = [item["concept"].name for item in matched_concepts if item.get("concept") and item["concept"].name]
    if not terms:
        terms = [term for term in re.split(r"[\s，。！？、：；,.;:!?]+", question.strip()) if 2 <= len(term) <= 24][:5]
    if not terms:
        return results
    query = db.query(StudyNote).filter(
        StudyNote.archived.is_(False),
        or_(*[or_(StudyNote.title.ilike(f"%{t}%"), StudyNote.content.ilike(f"%{t}%")) for t in terms]),
    )
    if seen:
        query = query.filter(~StudyNote.id.in_(seen))
    lower_terms = [t.casefold() for t in terms]
    scored = []
    for note in query.limit(20).all():
        hay = f"{note.title} {note.content}".casefold()
        score = sum(hay.count(t) for t in lower_terms) + (2 if note.favorite else 0)
        scored.append((score, note.id, note))
    scored.sort(key=lambda x: (-x[0], -x[1]))
    for _, _, note in scored[:remaining]:
        results.append({"id": note.id, "title": note.title, "course": note.course, "content": note.content[:900], "pinned": False})
    return results


def format_study_notes(notes: list[dict]) -> str:
    if not notes:
        return ""
    return "\n".join(
        f"[N{item['id']}] {item['title']}（{item['course']}{' · 已钉选' if item.get('pinned') else ''}）\n{item['content']}"
        for item in notes
    )


def format_audited_sources(sources: list[dict]) -> str:
    if not sources:
        return "暂无经过审核的教材片段；不要声称已有教材出处。"
    parts = []
    for item in sources:
        is_approved = item.get("review_status", "approved") == "approved" and item.get("document_review_status", "approved") == "approved"
        tag = "已审核" if is_approved else "未校对草稿，注意核对 OCR/原页"
        pin = " · 已钉选" if item.get("pinned") else ""
        parts.append(f"[S{item['chunk_id']}] {item['document_title']} · {item.get('chapter') or '未分章'} · 第 {item.get('page_start') or '?'} 页（{tag}{pin}）\n{item['content'][:1600]}")
    return "\n".join(parts)


# ============================================================
# Format similar problems
# ============================================================

def format_similar_problems(
    problems,
    max_items: int = 5,
    max_content_length: int = 1500,
    max_solution_length: int = 2500,
):
    """
    将相似题目压缩成 Prompt。
    """

    if not problems:
        return "暂无高度相似的历史题目。"

    text_parts = []

    for problem in problems[:max_items]:

        content = (
            problem.get("content")
            or ""
        )

        solution = (
            problem.get("solution")
            or ""
        )

        content = content[
            :max_content_length
        ]

        solution = solution[
            :max_solution_length
        ]

        text_parts.append(
            f"""
历史相似题 ID：
{problem["id"]}

题目：
{problem["title"]}

题目内容：
{content}

已有解答：
{solution}

难度：
{problem.get("difficulty")}

知识点召回分数：
{problem.get("score")}

语义相似度：
{problem.get("similarity")}

相似原因：
{problem.get("reason")}

------------------------------
"""
        )

    return "\n".join(
        text_parts
    )


# ============================================================
# Format graph
# ============================================================

def format_graph_nodes(
    graph_nodes
):
    if not graph_nodes:
        return "暂无相关知识图谱信息。"

    text_parts = []

    for node in graph_nodes:

        text_parts.append(
            f"""
知识点：
{node["name"]}

类型：
{node["type"]}

描述：
{node["description"]}

领域：
{node["field"]}

层级：
{node["level"]}

"""
        )

    return "\n".join(
        text_parts
    )


def format_graph_relations(
    graph_relations
):
    if not graph_relations:
        return "暂无相关知识关系。"

    text_parts = []

    for relation in graph_relations:

        text_parts.append(
            f"""
{relation["source"]["name"]}
   -- {relation["relation"]} -->
{relation["target"]["name"]}

权重：
{relation["weight"]}

"""
        )

    return "\n".join(
        text_parts
    )


# ============================================================
# Main AI endpoint
# ============================================================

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
    deadline = started_at + REQUEST_BUDGET_SECONDS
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
        set_task_status(request_id, "succeeded", "缓存命中", db=db, question=user_question, result=cached)
        return cached

    # ========================================================
    # 1. 语义检索知识点
    # ========================================================

    emit_progress("检索相关知识点")
    explicit_tool_plan = plan_next_action(user_question, evidence=[], iterations=0, parameters=request.agent_parameters) if request.agent_mode else None
    local_retrieval_only = explicit_tool_plan is not None and explicit_tool_plan["action"] in {"exact_arithmetic", "exact_calculus", "polynomial_identity", "lean_check"}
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
    primary_timeout = 45.0 if request.deep_thinking else (30.0 if matched_concepts else 60.0)
    primary_max_tokens = 4096 if request.deep_thinking else 2400
    model_extra_body = None if request.deep_thinking else {"thinking": {"type": "disabled"}}

    # ========================================================
    # 7. 最终 DeepSeek 调用
    # ========================================================

    # A polynomial identity has a deterministic final answer. Do not expose
    # provisional model tokens that may contradict that result before the guard.
    deterministic_identity = any(item.get("evidence_type") == "polynomial_identity" for item in agent_tool_evidence)
    calculus_evidence = next((item for item in agent_tool_evidence if item.get("evidence_type") in {"symbolic_derivative", "exact_definite_integral"}), None)
    tool_boundary = next((item for item in agent_tool_evidence if (item.get("status") == "tool_error" and item.get("planned_action") in {"exact_calculus", "polynomial_identity"}) or (item.get("status") == "needs_clarification" and item.get("planned_action") == "request_clarification")), None)
    deterministic_tool_answer = deterministic_identity or calculus_evidence is not None or tool_boundary is not None
    if deterministic_tool_answer:
        stream_callback = None
    answer_source = "exact_tool" if deterministic_tool_answer else "deepseek"
    reasoning_parts: list[str] = []
    def on_reasoning_chunk(text: str):
        reasoning_parts.append(text)
        if reasoning_callback is not None:
            reasoning_callback(text)
    try:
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
