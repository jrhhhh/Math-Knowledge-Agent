import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.time_utils import utcnow_naive
from app.database import SessionLocal
from app.models.problem import Problem
from app.models.problem_attempt import ProblemAttempt
from app.models.problem_hint import ProblemHint
from app.models.problem_concept import ProblemConcept
from app.models.concept import Concept
from app.models.concept_learning_progress import ConceptLearningProgress
from app.models.concept_relation import ConceptRelation


router = APIRouter(prefix="/problems", tags=["Problem Attempts"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def attempt_response(attempt: ProblemAttempt) -> dict:
    return {
        "id": attempt.id,
        "problem_id": attempt.problem_id,
        "answer": attempt.answer,
        "status": attempt.status,
        "correctness": attempt.correctness,
        "error_type": attempt.error_type,
        "feedback": attempt.feedback,
        "hint_level": attempt.hint_level,
        "independent": attempt.independent,
        "created_at": attempt.created_at.isoformat() if attempt.created_at else None,
        "reviewed_at": attempt.reviewed_at.isoformat() if attempt.reviewed_at else None,
        "parent_attempt_id": attempt.parent_attempt_id,
        "first_error_step": attempt.first_error_step,
        "analysis": json.loads(attempt.analysis_json) if attempt.analysis_json else None,
        "lean_review": json.loads(attempt.lean_review_json) if attempt.lean_review_json else None,
    }


@router.post("/{problem_id}/attempts")
def submit_attempt(problem_id: int, payload: dict, db: Session = Depends(get_db)):
    problem = db.query(Problem).filter(Problem.id == problem_id).first()
    answer = str(payload.get("answer", "")).strip()
    if problem is None:
        raise HTTPException(status_code=404, detail="Problem not found")
    if not answer:
        raise HTTPException(status_code=422, detail="answer 不能为空")
    parent_id = payload.get("parent_attempt_id")
    if parent_id is not None:
        parent = db.query(ProblemAttempt).filter(ProblemAttempt.id == parent_id).first()
        if parent is None or parent.problem_id != problem_id:
            raise HTTPException(status_code=422, detail="修订必须关联同一题目的原作答")
    attempt = ProblemAttempt(
        problem_id=problem_id,
        answer=answer,
        hint_level=max(0, int(payload.get("hint_level", 0) or 0)),
        independent="yes" if payload.get("independent") is True else "unknown",
        parent_attempt_id=parent_id,
    )
    db.add(attempt)
    db.commit()
    db.refresh(attempt)
    return {**attempt_response(attempt), "message": "作答已记录，数学正确性等待审核。"}


@router.get("/{problem_id}/hints")
def list_hints(problem_id: int, level: int = 0, db: Session = Depends(get_db)):
    if db.query(Problem).filter(Problem.id == problem_id).first() is None:
        raise HTTPException(status_code=404, detail="Problem not found")
    level = max(0, min(int(level), 5))
    query = db.query(ProblemHint).filter(ProblemHint.problem_id == problem_id, ProblemHint.review_status == "approved")
    if level:
        query = query.filter(ProblemHint.level <= level)
    hints = query.order_by(ProblemHint.level.asc()).all()
    return {"problem_id": problem_id, "level": level, "items": [{"level": item.level, "content": item.content} for item in hints], "max_level": db.query(ProblemHint).filter(ProblemHint.problem_id == problem_id, ProblemHint.review_status == "approved").count()}


@router.get("/{problem_id}/attempts")
def list_attempts(problem_id: int, db: Session = Depends(get_db)):
    if db.query(Problem).filter(Problem.id == problem_id).first() is None:
        raise HTTPException(status_code=404, detail="Problem not found")
    attempts = db.query(ProblemAttempt).filter(ProblemAttempt.problem_id == problem_id).order_by(ProblemAttempt.id.desc()).all()
    return {"problem_id": problem_id, "items": [attempt_response(item) for item in attempts]}


@router.put("/attempts/{attempt_id}/review")
def review_attempt(attempt_id: int, payload: dict, db: Session = Depends(get_db)):
    attempt = db.query(ProblemAttempt).filter(ProblemAttempt.id == attempt_id).first()
    if attempt is None:
        raise HTTPException(status_code=404, detail="Attempt not found")
    correctness = payload.get("correctness")
    if correctness not in {"correct", "partially_correct", "incorrect", "unverified"}:
        raise HTTPException(status_code=422, detail="correctness 必须是可审核状态")
    first_error = payload.get("first_error_step")
    if first_error is not None and (type(first_error) is not int or first_error < 1):
        raise HTTPException(status_code=422, detail="首错步骤应为正整数")
    attempt.first_error_step = first_error if correctness in {"incorrect", "partially_correct"} else None
    attempt.correctness = correctness
    attempt.status = "reviewed" if correctness != "unverified" else "submitted"
    attempt.error_type = str(payload["error_type"]).strip() if payload.get("error_type") else None
    attempt.feedback = str(payload["feedback"]).strip() if payload.get("feedback") else None
    attempt.independent = "yes" if payload.get("independent") is True else ("no" if payload.get("independent") is False else attempt.independent)
    attempt.reviewed_at = utcnow_naive() if attempt.status == "reviewed" else None
    learning_update = update_learning_from_attempt(attempt, db)
    db.commit()
    db.refresh(attempt)
    return {**attempt_response(attempt), "learning_update": learning_update}


@router.post("/attempts/{attempt_id}/analyze")
def analyze_attempt(attempt_id: int, db: Session = Depends(get_db)):
    """Persist a model/structural suggestion without granting correctness."""
    from app.api.ai import ProofAnalyzeRequest, analyze_proof
    attempt = db.query(ProblemAttempt).filter(ProblemAttempt.id == attempt_id).first()
    if attempt is None:
        raise HTTPException(status_code=404, detail="Attempt not found")
    problem = db.query(Problem).filter(Problem.id == attempt.problem_id).first()
    analysis = analyze_proof(ProofAnalyzeRequest(question=problem.content, proof=attempt.answer), db)
    attempt.analysis_json = json.dumps(analysis, ensure_ascii=False)
    db.commit()
    return attempt_response(attempt)


@router.post("/attempts/{attempt_id}/lean-review")
def lean_review_attempt(attempt_id: int, payload: dict | None = None, db: Session = Depends(get_db)):
    """Run locked-signature step-by-step Lean 4 review on a submitted attempt."""
    from app.ai.lean_review import run_locked_lean_review

    payload = payload or {}
    attempt = db.query(ProblemAttempt).filter(ProblemAttempt.id == attempt_id).first()
    if attempt is None:
        raise HTTPException(status_code=404, detail="Attempt not found")
    problem = db.query(Problem).filter(Problem.id == attempt.problem_id).first()
    if problem is None:
        raise HTTPException(status_code=404, detail="Problem not found")
    if (problem.formal_status or "none") != "locked" or not (problem.formal_statement or "").strip():
        raise HTTPException(status_code=422, detail="该题目尚未锁定 Lean 4 定理签名，请先配置并锁定签名。")

    mode = str(payload.get("mode") or "auto").strip().lower()
    if mode not in {"auto", "lean", "natural_language"}:
        raise HTTPException(status_code=422, detail="mode 仅支持 auto、lean 或 natural_language。")
    auto_confirm = bool(payload.get("auto_confirm_direct_lean"))

    review = run_locked_lean_review(
        question=problem.content,
        formal_statement=problem.formal_statement,
        proof_text=attempt.answer,
        theorem_name=problem.formal_theorem_name,
        imports=problem.formal_imports or "",
        mode=mode,
    )
    attempt.lean_review_json = json.dumps(review, ensure_ascii=False)

    learning_update = None
    # Strictly only direct user-supplied Lean 4 proof passing kernel + standard axioms may auto-confirm.
    if (
        auto_confirm
        and review.get("input_mode") == "lean"
        and review.get("review_status") == "formally_verified"
        and review.get("axioms_ok") is True
    ):
        attempt.correctness = "correct"
        attempt.status = "reviewed"
        attempt.first_error_step = None
        attempt.error_type = None
        attempt.feedback = "已通过锁定签名下的 Lean 4 内核与标准公理审计。"
        attempt.reviewed_at = utcnow_naive()
        learning_update = update_learning_from_attempt(attempt, db)

    db.commit()
    db.refresh(attempt)
    response = attempt_response(attempt)
    if learning_update is not None:
        response["learning_update"] = learning_update
    return response


@router.get("/next")
def recommend_next_problem(problem_id: int | None = None, db: Session = Depends(get_db)):
    """Recommend a traceable remediation or retest problem from reviewed & Lean evidence."""
    from app.ai.lean_tutor import aggregate_lean_analytics

    current = db.query(Problem).filter(Problem.id == problem_id).first() if problem_id else None
    target_concept_ids = []
    reason = "继续练习当前知识点"
    lean_focus = None
    analytics = aggregate_lean_analytics(db)
    top_weak = analytics.get("top_weakness")

    if current:
        target_concept_ids = [link.concept_id for link in db.query(ProblemConcept).filter(ProblemConcept.problem_id == current.id).all()]
        latest = db.query(ProblemAttempt).filter(ProblemAttempt.problem_id == current.id).order_by(ProblemAttempt.id.desc()).first()
        if latest and latest.correctness in {"incorrect", "partially_correct"}:
            reason = "上一题尚未独立掌握，建议用同知识点重测"
        if latest and latest.lean_review_json:
            try:
                lr = json.loads(latest.lean_review_json)
                diags = lr.get("diagnoses_zh") or []
                if diags:
                    lean_focus = diags[0].get("category")
            except Exception:
                pass
    if lean_focus is None and top_weak:
        lean_focus = top_weak["category"]

    query = db.query(Problem)
    if target_concept_ids:
        query = query.join(ProblemConcept, ProblemConcept.problem_id == Problem.id).filter(ProblemConcept.concept_id.in_(target_concept_ids))
    if current:
        query = query.filter(Problem.id != current.id)
    candidates = query.order_by(Problem.id.asc()).all()
    if not candidates and current:
        candidates = db.query(Problem).filter(Problem.id != current.id).order_by(Problem.id.asc()).all()
        if candidates and top_weak:
            reason = f"针对你的高频 Lean 卡壳点（{top_weak['label_zh']}）推荐专项练习"
    if not candidates and current:
        candidates = [current]
        reason = "当前知识点暂无其他题目，建议重新作答"
    if not candidates:
        return {"item": None, "reason": "题库暂无可推荐练习", "lean_focus": lean_focus}

    def has_independent_success(item):
        return db.query(ProblemAttempt).filter(ProblemAttempt.problem_id == item.id, ProblemAttempt.correctness == "correct", ProblemAttempt.independent == "yes").first() is not None

    def matches_lean_weakness(item) -> int:
        txt = f"{item.title} {item.content} {item.formal_statement or ''}"
        if lean_focus in {"arithmetic_counterexample", "real_counterexample"} and any(k in txt for k in ("≤", "不等式", "下界", "有界", "凸")):
            return 0
        if lean_focus in {"unsolved_goal", "shortcut_detected"} and item.formal_status == "locked":
            return 0
        return 0 if item.formal_status == "locked" else 1

    candidates.sort(key=lambda item: (has_independent_success(item), matches_lean_weakness(item), item.id))
    item = candidates[0]
    return {
        "reason": reason,
        "lean_focus": lean_focus,
        "item": {"id": item.id, "title": item.title, "content": item.content, "difficulty": item.difficulty, "formal_status": item.formal_status or "none"},
    }


def update_learning_from_attempt(attempt: ProblemAttempt, db: Session) -> dict:
    """Turn reviewed work into conservative learning evidence.

    Only an independently correct attempt can complete a concept. A prompted or
    partially correct attempt remains learning; an incorrect attempt exposes
    prerequisite concepts as remediation suggestions.
    """
    links = db.query(ProblemConcept).filter(ProblemConcept.problem_id == attempt.problem_id).all()
    if not links or attempt.correctness == "unverified":
        return {"updated_concept_ids": [], "remediation": []}
    now = utcnow_naive()
    completed_ids = []
    for link in links:
        item = db.query(ConceptLearningProgress).filter(
            ConceptLearningProgress.profile_id == "local",
            ConceptLearningProgress.concept_id == link.concept_id,
        ).first()
        status = "completed" if attempt.correctness == "correct" and attempt.independent == "yes" else "learning"
        if item is None:
            item = ConceptLearningProgress(profile_id="local", concept_id=link.concept_id, status=status)
            db.add(item)
        else:
            # Never downgrade an independently mastered concept because of a later miss.
            if item.status != "completed":
                item.status = status
        item.updated_at = now
        if item.status == "completed":
            item.completed_at = item.completed_at or now
            completed_ids.append(link.concept_id)
        elif status == "learning":
            item.completed_at = None
    remediation = []
    if attempt.correctness in {"incorrect", "partially_correct"}:
        prerequisite_ids = set()
        for link in links:
            prerequisite_ids.update(
                relation.source_concept_id
                for relation in db.query(ConceptRelation).filter(ConceptRelation.target_concept_id == link.concept_id).all()
            )
        if prerequisite_ids:
            concepts = db.query(Concept).filter(Concept.id.in_(prerequisite_ids)).order_by(Concept.level.asc(), Concept.id.asc()).all()
            remediation = [{"id": item.id, "name": item.name, "type": item.type} for item in concepts[:5]]
    return {"updated_concept_ids": completed_ids, "remediation": remediation}
