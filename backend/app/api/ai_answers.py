"""Answer history, feedback, human review, heuristic evaluation, and evidence endpoints."""
from __future__ import annotations

import csv
import io
import re

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.answer_quality import evaluate_answer
from app.core.time_utils import utcnow_naive
from app.database import get_db
from app.models.answer_evidence import AnswerEvidence
from app.models.answer_record import AnswerFeedback, AnswerRecord
from app.models.answer_review import AnswerReview
from app.models.answer_review_event import AnswerReviewEvent
from app.security import require_admin

router = APIRouter()


class FeedbackRequest(BaseModel):
    rating: int
    feedback: str | None = None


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


@router.get("/answers")
def list_answers(
    source: str | None = None,
    level: str | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    query = db.query(AnswerRecord)
    if source:
        query = query.filter(AnswerRecord.answer_source == source)
    if level == "good":
        query = query.filter(AnswerRecord.quality_score >= 0.75)
    elif level == "partial":
        query = query.filter(AnswerRecord.quality_score >= 0.5, AnswerRecord.quality_score < 0.75)
    elif level == "weak":
        query = query.filter(AnswerRecord.quality_score < 0.5)
    total = query.count()
    items = query.order_by(AnswerRecord.created_at.desc()).offset(offset).limit(limit).all()
    return {
        "items": [
            {
                "id": item.id,
                "request_id": item.request_id,
                "question": item.question,
                "answer_source": item.answer_source,
                "quality_score": item.quality_score,
                "duration_seconds": item.duration_seconds,
                "created_at": item.created_at.isoformat(),
            }
            for item in items
        ],
        "total": total,
        "offset": offset,
        "limit": limit,
    }


@router.get("/answers/export")
def export_answers(source: str | None = None, level: str | None = None, db: Session = Depends(get_db)):
    data = list_answers(source=source, level=level, offset=0, limit=200, db=db)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["id", "question", "answer_source", "quality_score", "duration_seconds", "created_at"])
    for item in data["items"]:
        writer.writerow([
            item["id"],
            item["question"],
            item["answer_source"],
            item["quality_score"],
            item["duration_seconds"],
            item["created_at"],
        ])
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=answer-history.csv"},
    )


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
    correctness_counts = {
        status: sum(1 for item in reviewed if item.correctness == status)
        for status in ("correct", "partially_correct", "incorrect")
    }
    return {
        "total": len(records),
        "feedback_count": len(feedback),
        "correctness_review_count": len(reviewed),
        "correctness_counts": correctness_counts,
        "average_rating": round(sum(item.rating for item in feedback) / len(feedback), 2) if feedback else None,
        "by_source": by_source,
        "quality_levels": {
            "good": sum(1 for item in records if (item.quality_score or 0) >= 0.75),
            "partial": sum(1 for item in records if 0.5 <= (item.quality_score or 0) < 0.75),
            "weak": sum(1 for item in records if (item.quality_score or 0) < 0.5),
        },
    }


@router.get("/answers/{answer_id}")
def get_answer(answer_id: int, db: Session = Depends(get_db)):
    item = db.query(AnswerRecord).filter(AnswerRecord.id == answer_id).first()
    if item is None:
        raise HTTPException(status_code=404, detail="回答记录不存在。")
    feedback = db.query(AnswerFeedback).filter(AnswerFeedback.answer_id == answer_id).order_by(AnswerFeedback.created_at.desc()).all()
    return {
        "id": item.id,
        "request_id": item.request_id,
        "question": item.question,
        "answer": item.answer,
        "answer_source": item.answer_source,
        "quality_score": item.quality_score,
        "duration_seconds": item.duration_seconds,
        "created_at": item.created_at.isoformat(),
        "feedback": [
            {"id": entry.id, "rating": entry.rating, "feedback": entry.feedback, "created_at": entry.created_at.isoformat()}
            for entry in feedback
        ],
    }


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
    return {
        "items": [
            {
                "id": item.id,
                "answer_id": item.answer_id,
                "status": item.status,
                "note": item.note,
                "correctness": item.correctness,
                "conclusion": item.conclusion,
                "conditions": item.conditions,
                "reasoning": item.reasoning,
                "citations": item.citations,
                "created_at": item.created_at.isoformat(),
                "reviewed_at": item.reviewed_at.isoformat() if item.reviewed_at else None,
            }
            for item in items
        ],
        "total": len(items),
    }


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
    fields = {
        "correctness": request.correctness,
        "conclusion": request.conclusion,
        "conditions": request.conditions,
        "reasoning": request.reasoning,
        "citations": request.citations,
    }
    if any(value not in allowed for value in fields.values()):
        raise HTTPException(status_code=422, detail="正确性字段必须是 correct、partially_correct、incorrect 或 unverified。")
    item.status, item.note = request.status, request.note
    for field, value in fields.items():
        setattr(item, field, value)
    item.reviewed_at = utcnow_naive() if request.status != "pending" else None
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
    return {
        "items": [
            {"id": item.id, "review_id": item.review_id, "action": item.action, "note": item.note, "created_at": item.created_at.isoformat()}
            for item in items
        ],
        "total": len(items),
    }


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
        # This endpoint only performs structural heuristics. Never expose the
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


@router.get("/answers/{answer_id}/evidence")
def answer_evidence(answer_id: int, db: Session = Depends(get_db)):
    if db.query(AnswerRecord).filter(AnswerRecord.id == answer_id).first() is None:
        raise HTTPException(status_code=404, detail="回答记录不存在。")
    items = db.query(AnswerEvidence).filter(AnswerEvidence.answer_id == answer_id).order_by(AnswerEvidence.id.asc()).all()
    return {
        "items": [
            {
                "id": item.id,
                "answer_id": item.answer_id,
                "evidence_type": item.evidence_type,
                "status": item.status,
                "subject": item.subject,
                "method": item.method,
                "assumptions": item.assumptions,
                "details": item.details,
                "created_at": item.created_at.isoformat(),
            }
            for item in items
        ],
        "total": len(items),
    }
