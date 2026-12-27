"""AI operations, security alerts, task status/claims/subgoals, request logs, retry queue, and telemetry."""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import time
import urllib.request
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.analyzer import backup_client, primary_api_key, primary_base_url, primary_model, primary_timeout
from app.ai.circuit_breaker import snapshot as circuit_snapshot
from app.ai.retry_queue import cancel_job, enqueue, get_job, queue_stats
from app.ai.telemetry import snapshot
from app.core.time_utils import utcnow_naive
from app.database import SessionLocal, get_db
from app.models.agent_claim import AgentClaim
from app.models.agent_failed_path import AgentFailedPath
from app.models.agent_subgoal import AgentSubgoal
from app.models.agent_task_event import AgentTaskEvent
from app.models.agent_verification_report import AgentVerificationReport
from app.models.ai_request_log import AIRequestLog
from app.models.ai_retry_job import AIRetryJob
from app.models.ai_task_status import AITaskStatus
from app.models.answer_record import AnswerRecord
from app.models.security_event import SecurityEvent
from app.security import (
    _LOCKOUT_SECONDS,
    alert_delivery_allowed,
    clear_login_failures,
    issue_admin_token,
    login_allowed,
    mark_alert_delivered,
    record_login_failure,
    record_security_event,
    require_admin,
)

router = APIRouter()


def _ai():
    import app.api.ai as ai_mod
    return ai_mod


class AdminLoginRequest(BaseModel):
    key: str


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


class RetryRequest(BaseModel):
    operation: str = "related_graph"
    question: str
    conversation_id: int | None = None
    priority: int = 0


@router.post("/auth/login")
def admin_login(request: AdminLoginRequest, http_request: Request):
    identity = http_request.client.host if http_request.client else "unknown"
    if not login_allowed(identity):
        record_security_event("login_rate_limited", http_request, "too many failures")
        raise HTTPException(
            status_code=429,
            detail="登录失败次数过多，请 5 分钟后重试。",
            headers={"Retry-After": str(_LOCKOUT_SECONDS)},
        )
    configured = os.getenv("MATH_AGENT_ADMIN_KEY", "").strip()
    if not configured or not hmac.compare_digest(request.key, configured):
        record_login_failure(identity)
        record_security_event("login_failed", http_request, "invalid key")
        raise HTTPException(status_code=401, detail="管理员密钥无效。")
    clear_login_failures(identity)
    record_security_event("login_succeeded", http_request)
    return {"access_token": issue_admin_token(configured), "token_type": "bearer", "expires_in": 3600}


@router.get("/security-events")
def security_events(
    event: str | None = None,
    ip: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    query = db.query(SecurityEvent)
    if event:
        query = query.filter(SecurityEvent.event == event)
    if ip:
        query = query.filter(SecurityEvent.ip_address == ip)
    items = query.order_by(SecurityEvent.created_at.desc()).limit(limit).all()
    return {
        "items": [
            {
                "id": item.id,
                "event": item.event,
                "ip_address": item.ip_address,
                "path": item.path,
                "detail": item.detail,
                "created_at": item.created_at.isoformat(),
            }
            for item in items
        ],
        "total": len(items),
    }


@router.get("/security-alerts")
def security_alerts(db: Session = Depends(get_db)):
    cutoff = utcnow_naive() - timedelta(minutes=10)
    recent = db.query(SecurityEvent).filter(SecurityEvent.created_at >= cutoff).all()
    counts = {}
    by_ip = {}
    for item in recent:
        counts[item.event] = counts.get(item.event, 0) + 1
        if item.ip_address and item.event in {"login_failed", "login_rate_limited", "admin_denied"}:
            by_ip[item.ip_address] = by_ip.get(item.ip_address, 0) + 1
    alerts = [
        {
            "severity": "high",
            "type": "ip_abuse",
            "ip_address": ip,
            "count": count,
            "message": "该 IP 最近 10 分钟出现多次管理安全事件。",
        }
        for ip, count in by_ip.items()
        if count >= 3
    ]
    if counts.get("login_rate_limited", 0):
        alerts.append({
            "severity": "high",
            "type": "login_rate_limit",
            "count": counts["login_rate_limited"],
            "message": "检测到登录限流事件。",
        })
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
    metrics["request_budget_seconds"] = _ai().REQUEST_BUDGET_SECONDS
    metrics["backup_model_configured"] = backup_client is not None
    try:
        from app.ai.analyzer import provider_routing_summary
        from app.ai.local_vision import local_vision_capabilities
        from app.ai.tool_capabilities import capability_snapshot
        metrics["routing_profiles"] = {
            **provider_routing_summary(),
            "local_vision": local_vision_capabilities(),
            "lean": capability_snapshot().get("formal_verification", {}),
        }
    except Exception:
        metrics["routing_profiles"] = {}
    metrics["request_logs_deleted"] = cleanup_request_logs()
    return metrics


@router.get("/tasks")
def list_task_statuses(
    status: str | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    query = db.query(AITaskStatus)
    if status:
        query = query.filter(AITaskStatus.status == status)
    total = query.count()
    items = query.order_by(AITaskStatus.updated_at.desc()).offset(offset).limit(limit).all()
    return {
        "items": [
            {
                "request_id": item.request_id,
                "question": item.question,
                "status": item.status,
                "stage": item.stage,
                "detail": item.detail,
                "goal": item.goal,
                "termination_reason": item.termination_reason,
                "updated_at": item.updated_at.isoformat() if item.updated_at else None,
            }
            for item in items
        ],
        "total": total,
        "offset": offset,
        "limit": limit,
    }


@router.post("/tasks/cleanup")
def cleanup_task_statuses(
    older_than_days: int = Query(default=30, ge=1, le=3650),
    db: Session = Depends(get_db),
    _: bool = Depends(require_admin),
):
    cutoff = utcnow_naive() - timedelta(days=older_than_days)
    terminal = ("succeeded", "failed", "cancelled")
    deleted = db.query(AITaskStatus).filter(
        AITaskStatus.status.in_(terminal),
        AITaskStatus.updated_at < cutoff,
    ).delete(synchronize_session=False)
    db.commit()
    return {"deleted": deleted, "older_than_days": older_than_days, "cutoff": cutoff.isoformat()}


@router.get("/tasks/{request_id}/events")
def task_events(request_id: str, db: Session = Depends(get_db)):
    if db.query(AITaskStatus).filter(AITaskStatus.request_id == request_id).first() is None:
        raise HTTPException(status_code=404, detail="未找到该问答任务。")
    items = db.query(AgentTaskEvent).filter(AgentTaskEvent.request_id == request_id).order_by(AgentTaskEvent.id.asc()).all()
    return {
        "request_id": request_id,
        "items": [
            {
                "id": item.id,
                "status": item.status,
                "stage": item.stage,
                "detail": item.detail,
                "created_at": item.created_at.isoformat(),
            }
            for item in items
        ],
        "total": len(items),
    }


@router.get("/tasks/{request_id}/subgoals")
def list_subgoals(request_id: str, db: Session = Depends(get_db)):
    items = db.query(AgentSubgoal).filter(AgentSubgoal.request_id == request_id).order_by(AgentSubgoal.id.asc()).all()
    return {
        "request_id": request_id,
        "items": [
            {
                "id": item.id,
                "title": item.title,
                "status": item.status,
                "depends_on": json.loads(item.depends_on or "[]"),
                "source": item.source,
                "created_at": item.created_at.isoformat(),
                "updated_at": item.updated_at.isoformat(),
            }
            for item in items
        ],
        "total": len(items),
    }


def claim_payload(item):
    return {
        "id": item.id,
        "request_id": item.request_id,
        "statement": item.statement,
        "status": item.status,
        "source": item.source,
        "depends_on": json.loads(item.depends_on),
        "invalidation_reason": item.invalidation_reason,
    }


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
    item = AgentClaim(
        request_id=request_id,
        statement=request.statement.strip(),
        source=request.source.strip(),
        depends_on=json.dumps(sorted(set(request.depends_on))),
        status="needs_review" if blocked else "unverified",
        invalidation_reason="上游依赖已失效" if blocked else None,
    )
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
        saved.setdefault("status_before_claim_review", saved.get("status"))
        saved["status"] = "needs_review"
        saved["claim_review"] = {
            "retracted_claim_id": claim_id,
            "affected_ids": sorted(affected),
            "reason": request.reason.strip(),
            "scope": "task_claim_dependencies",
        }
        task.termination_reason = "claim_retracted"
        _ai().set_task_status(
            request_id,
            "needs_review",
            "任务含已撤回前提，需要复核依赖结论",
            request.reason.strip(),
            db=db,
            result=saved,
        )
    return {"affected_ids": sorted(affected), "items": [claim_payload(item) for item in items if item.id in affected]}


@router.post("/tasks/{request_id}/subgoals", status_code=201)
def create_subgoal(request_id: str, request: AgentSubgoalRequest, db: Session = Depends(get_db)):
    if not request.title.strip():
        raise HTTPException(status_code=422, detail="子目标标题不能为空。")
    if request.status not in {"pending", "running", "completed", "blocked", "refuted"}:
        raise HTTPException(status_code=422, detail="无效的子目标状态。")
    item = AgentSubgoal(
        request_id=request_id,
        title=request.title.strip(),
        status=request.status,
        depends_on=json.dumps(request.depends_on, ensure_ascii=False),
        source=request.source,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return {
        "id": item.id,
        "request_id": item.request_id,
        "title": item.title,
        "status": item.status,
        "depends_on": request.depends_on,
        "source": item.source,
    }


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
    return {
        "id": item.id,
        "request_id": item.request_id,
        "title": item.title,
        "status": item.status,
        "depends_on": json.loads(item.depends_on or "[]"),
        "source": item.source,
        "updated_at": item.updated_at.isoformat(),
    }


@router.get("/tasks/{request_id}/verification-reports")
def verification_reports(request_id: str, db: Session = Depends(get_db)):
    items = db.query(AgentVerificationReport).filter(AgentVerificationReport.request_id == request_id).order_by(AgentVerificationReport.id.asc()).all()
    return {
        "request_id": request_id,
        "items": [
            {
                "id": x.id,
                "evidence_type": x.evidence_type,
                "status": x.status,
                "subject": x.subject,
                "details": json.loads(x.details or "{}"),
                "created_at": x.created_at.isoformat(),
            }
            for x in items
        ],
        "total": len(items),
    }


@router.get("/tasks/{request_id}/failed-paths")
def failed_paths(request_id: str, db: Session = Depends(get_db)):
    items = db.query(AgentFailedPath).filter(AgentFailedPath.request_id == request_id).order_by(AgentFailedPath.id.asc()).all()
    return {
        "request_id": request_id,
        "items": [
            {
                "id": x.id,
                "action": x.action,
                "reason": x.reason,
                "details": x.details,
                "created_at": x.created_at.isoformat(),
            }
            for x in items
        ],
        "total": len(items),
    }


@router.post("/tasks/{request_id}/retry")
def retry_task(request_id: str, db: Session = Depends(get_db)):
    item = db.query(AITaskStatus).filter(AITaskStatus.request_id == request_id).first()
    if item is None:
        raise HTTPException(status_code=404, detail="未找到该问答任务。")
    if item.status not in {"failed", "cancelled"}:
        raise HTTPException(status_code=409, detail="只有失败或取消的任务可以重新执行。")
    job_id = enqueue("answer", item.question, max_attempts=2, priority=8)
    _ai().set_task_status(request_id, "queued", "已重新加入重试队列", f"retry_job_id={job_id}", db=db, question=item.question)
    return {"request_id": request_id, "job_id": job_id, "status": "queued"}


@router.get("/tasks/{request_id}")
def task_status(request_id: str, db: Session = Depends(get_db)):
    """Return the live in-process state plus the durable request-log result."""
    ai_mod = _ai()
    with ai_mod._task_status_lock:
        live = dict(ai_mod._task_status.get(request_id, {}))
    persisted = db.query(AITaskStatus).filter(AITaskStatus.request_id == request_id).first()
    if persisted:
        live.update({
            "request_id": persisted.request_id,
            "status": persisted.status,
            "stage": persisted.stage,
            "detail": persisted.detail,
            "question": persisted.question,
            "goal": persisted.goal,
            "termination_reason": persisted.termination_reason,
            "evidence_summary": json.loads(persisted.evidence_summary) if persisted.evidence_summary else None,
            "updated_at": persisted.updated_at.isoformat() if persisted.updated_at else live.get("updated_at"),
        })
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
    stream_result = ai_mod._stream_results.get(request_id)
    if stream_result:
        live["result"] = stream_result["value"]
    return live


@router.get("/metrics", response_class=PlainTextResponse)
def prometheus_metrics():
    ai_mod = _ai()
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
        f"math_agent_cache_entries {len(ai_mod._answer_cache)}",
        f"math_agent_cache_hits_total {ai_mod._cache_metrics['hits']}",
        f"math_agent_cache_misses_total {ai_mod._cache_metrics['misses']}",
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
    cutoff = utcnow_naive() - timedelta(days=retention_days)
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
    return {
        "request_id": log.request_id,
        "question": log.question,
        "status": log.status,
        "duration_seconds": log.duration_seconds,
        "error_code": log.error_code,
        "error_detail": log.error_detail,
        "created_at": log.created_at.isoformat() if log.created_at else None,
    }


@router.get("/requests")
def list_request_logs(
    status: str | None = Query(default=None),
    since: str | None = Query(default=None),
    until: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
):
    filtered = _request_log_query(db, status, since, until)
    total = filtered.count()
    items = filtered.limit(limit).all()
    return {"items": [_request_log_item(log) for log in items], "total": total, "limit": limit}


@router.get("/requests/export")
def export_request_logs(
    status: str | None = Query(default=None),
    since: str | None = Query(default=None),
    until: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=["request_id", "question", "status", "duration_seconds", "error_code", "error_detail", "created_at"])
    writer.writeheader()
    for log in _request_log_query(db, status, since, until).limit(5000).all():
        writer.writerow(_request_log_item(log))
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=ai-request-logs.csv"},
    )


@router.get("/requests/{request_id}")
def get_request_log(request_id: str, db: Session = Depends(get_db)):
    logs = db.query(AIRequestLog).filter(AIRequestLog.request_id == request_id).order_by(AIRequestLog.created_at.desc()).all()
    if not logs:
        raise HTTPException(status_code=404, detail="请求追踪记录不存在。")
    return {
        "request_id": request_id,
        "items": [
            {
                "status": log.status,
                "duration_seconds": log.duration_seconds,
                "error_code": log.error_code,
                "error_detail": log.error_detail,
                "created_at": log.created_at.isoformat() if log.created_at else None,
            }
            for log in logs
        ],
    }


def log_request_failure(db: Session, request_id: str, question: str, started_at: float, exc):
    code, detail = ("http_error", str(exc.detail)) if isinstance(exc, HTTPException) else _ai().classify_ai_error(exc)
    db.add(AIRequestLog(
        request_id=request_id,
        question=question,
        status="failed",
        duration_seconds=round(time.perf_counter() - started_at, 3),
        error_code=code,
        error_detail=detail,
    ))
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
    return {
        "items": [
            {
                "id": job.id,
                "operation": job.operation,
                "question": job.question,
                "conversation_id": job.conversation_id,
                "status": job.status,
                "attempts": job.attempts,
                "max_attempts": job.max_attempts,
                "error": job.error,
                "created_at": job.created_at.isoformat() if job.created_at else None,
                "updated_at": job.updated_at.isoformat() if job.updated_at else None,
            }
            for job in jobs
        ]
    }


@router.get("/retry-alerts")
def retry_alerts(window_minutes: int = Query(default=60, ge=1, le=10080), db: Session = Depends(get_db)):
    cutoff = utcnow_naive() - timedelta(minutes=window_minutes)
    jobs = db.query(AIRetryJob).filter(
        AIRetryJob.status == "failed",
        AIRetryJob.updated_at >= cutoff,
    ).order_by(AIRetryJob.updated_at.desc()).limit(20).all()
    trend = {}
    for job in jobs:
        if job.updated_at:
            bucket = job.updated_at.replace(minute=0, second=0, microsecond=0).isoformat()
            trend[bucket] = trend.get(bucket, 0) + 1
    provider_stats = snapshot().get("providers", {})
    provider_failure_rates = {}
    for name, value in provider_stats.items():
        total = (value.get("successes") or 0) + (value.get("failures") or 0)
        provider_failure_rates[name] = {
            "successes": value.get("successes", 0),
            "failures": value.get("failures", 0),
            "failure_rate": round(value.get("failures", 0) / total, 4) if total else None,
            "state": value.get("state", "unknown"),
        }
    return {
        "window_minutes": window_minutes,
        "alert": bool(jobs),
        "failed_count": len(jobs),
        "trend_by_hour": [{"hour": hour, "failed_count": count} for hour, count in sorted(trend.items())],
        "provider_failure_rates": provider_failure_rates,
        "items": [
            {
                "id": job.id,
                "question": job.question,
                "attempts": job.attempts,
                "max_attempts": job.max_attempts,
                "error": job.error,
                "updated_at": job.updated_at.isoformat() if job.updated_at else None,
            }
            for job in jobs
        ],
    }


@router.get("/ops-dashboard")
def operations_dashboard(window_minutes: int = Query(default=60, ge=1, le=10080), db: Session = Depends(get_db)):
    cutoff = utcnow_naive() - timedelta(minutes=window_minutes)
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
        provider_failure_rates[name] = {
            "failure_rate": round(value.get("failures", 0) / total, 4) if total else None,
            "successes": value.get("successes", 0),
            "failures": value.get("failures", 0),
            "state": value.get("state", "unknown"),
        }
    return {
        "window_minutes": window_minutes,
        "answer_count": len(answers),
        "average_quality": round(sum(quality_values) / len(quality_values), 3) if quality_values else None,
        "average_duration_seconds": round(sum(durations) / len(durations), 3) if durations else None,
        "failed_retry_jobs": failed_jobs,
        "by_source": by_source,
        "provider_failure_rates": provider_failure_rates,
        "health": "degraded" if failed_jobs else "healthy",
    }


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
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=ai-operations-dashboard.csv"},
    )
