"""Current mastery is derived from reviewed attempts, independently of completion history."""
from datetime import timedelta
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.core.time_utils import utcnow_naive
from app.database import SessionLocal
from app.models.problem import Problem
from app.models.problem_attempt import ProblemAttempt

router = APIRouter(prefix='/learning', tags=['Learning Review'])
INTERVALS = (1, 3, 7, 14, 30)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def review_state(attempts, now=None):
    now = now or utcnow_naive()
    reviewed = [item for item in sorted(attempts, key=lambda x:(x.created_at,x.id)) if item.correctness != 'unverified']
    if not reviewed:
        return None
    streak = 0
    first_success = None
    last_independent = None
    state = 'learning'
    for item in reviewed:
        independent = item.correctness == 'correct' and item.independent == 'yes' and item.hint_level == 0 and not item.parent_attempt_id
        if independent:
            if last_independent is None or item.created_at - last_independent >= timedelta(days=1):
                streak += 1
                first_success = first_success or item.created_at
                last_independent = item.created_at
            state = 'stable' if streak >= 3 and item.created_at - first_success >= timedelta(days=7) else 'independent_complete'
        else:
            streak = 0
            first_success = last_independent = None
            state = 'hinted_complete' if item.correctness == 'correct' else 'needs_review'
    last = reviewed[-1]
    days = INTERVALS[min(max(streak - 1,0), len(INTERVALS)-1)] if state in {'independent_complete','stable'} else 1
    anchor = last_independent if state in {'independent_complete','stable'} else last.created_at
    due = anchor + timedelta(days=days) if state != 'needs_review' else last.created_at
    pending = any(item.correctness == 'unverified' and (item.created_at,item.id) > (last.created_at,last.id) for item in attempts)
    return {'state':state,'due_at':due.isoformat(),'due':due <= now,'independent_streak':streak,
            'last_attempt_id':last.id,'last_feedback':last.feedback,'first_error_step':last.first_error_step,
            'has_error_history':any(x.correctness in {'incorrect','partially_correct'} for x in reviewed),
            'pending_retest':pending,'interval_days':days,'reviewed_count':len(reviewed)}


@router.get('/reviews')
def list_reviews(db: Session = Depends(get_db)):
    grouped = {}
    for attempt in db.query(ProblemAttempt).order_by(ProblemAttempt.created_at,ProblemAttempt.id).all():
        grouped.setdefault(attempt.problem_id,[]).append(attempt)
    now = utcnow_naive()
    items = []
    for problem in db.query(Problem).order_by(Problem.id).all():
        state = review_state(grouped.get(problem.id,[]), now)
        if state:
            items.append({'problem_id':problem.id,'title':problem.title,'content':problem.content,**state})
    items.sort(key=lambda x:(not x['due'],x['due_at'],x['problem_id']))
    return {'items':items,'as_of':now.isoformat(),'counts':{'due':sum(x['due'] for x in items),
            'stable':sum(x['state']=='stable' for x in items),'wrong_archive':sum(x['has_error_history'] for x in items),
            'pending':sum(x['pending_retest'] for x in items)}}


@router.get('/lean-analytics')
def get_lean_analytics(db: Session = Depends(get_db)):
    from app.ai.lean_tutor import aggregate_lean_analytics

    return aggregate_lean_analytics(db)


@router.get('/today-dashboard')
def get_today_dashboard(db: Session = Depends(get_db)):
    """Fast local SQLite aggregation of due reviews, unreviewed textbook chapters, unfinished derivations, and weak prerequisites."""
    from sqlalchemy import func
    from app.ai.lean_tutor import aggregate_lean_analytics
    from app.models.concept import Concept
    from app.models.concept_learning_progress import ConceptLearningProgress
    from app.models.concept_relation import ConceptRelation
    from app.models.conversation import Conversation
    from app.models.knowledge_source import KnowledgeChunk, KnowledgeDocument

    reviews_data = list_reviews(db)
    due_items = [it for it in reviews_data["items"] if it["due"]][:5]

    # 2. Unreviewed high-frequency textbook chapters/documents
    chunk_rows = (
        db.query(
            KnowledgeDocument.id,
            KnowledgeDocument.title,
            KnowledgeDocument.chapter,
            func.count(KnowledgeChunk.id).label("unreviewed_count"),
            func.min(KnowledgeChunk.page_start).label("first_page"),
        )
        .join(KnowledgeChunk, KnowledgeChunk.document_id == KnowledgeDocument.id)
        .filter(KnowledgeChunk.review_status == "unreviewed")
        .group_by(KnowledgeDocument.id, KnowledgeDocument.title, KnowledgeDocument.chapter)
        .order_by(func.count(KnowledgeChunk.id).desc())
        .limit(4)
        .all()
    )
    unreviewed_chapters = [
        {
            "document_id": r[0],
            "title": r[1],
            "chapter": r[2] or "",
            "unreviewed_chunks": int(r[3] or 0),
            "first_page": int(r[4] or 1),
        }
        for r in chunk_rows
    ]

    # 3. Unfinished / needs-revision attempts & recent active study conversations
    pending_attempts_q = (
        db.query(ProblemAttempt, Problem)
        .join(Problem, Problem.id == ProblemAttempt.problem_id)
        .filter(ProblemAttempt.correctness.in_(("unverified", "incorrect", "partially_correct")))
        .order_by(ProblemAttempt.id.desc())
        .limit(4)
        .all()
    )
    unfinished_attempts = [
        {
            "attempt_id": att.id,
            "problem_id": prob.id,
            "problem_title": prob.title,
            "correctness": att.correctness,
            "first_error_step": att.first_error_step,
            "formal_locked": prob.formal_status == "locked",
        }
        for att, prob in pending_attempts_q
    ]
    recent_convs = [
        {"id": c.id, "title": c.title, "updated_at": c.updated_at.isoformat() if c.updated_at else None}
        for c in db.query(Conversation).order_by(Conversation.updated_at.desc(), Conversation.id.desc()).limit(3).all()
    ]

    # 4. Weak concepts & prerequisites + Lean profile
    learning_rows = (
        db.query(ConceptLearningProgress, Concept)
        .join(Concept, Concept.id == ConceptLearningProgress.concept_id)
        .filter(ConceptLearningProgress.status == "learning")
        .order_by(ConceptLearningProgress.updated_at.desc())
        .limit(5)
        .all()
    )
    completed_ids = {
        r[0] for r in db.query(ConceptLearningProgress.concept_id).filter(ConceptLearningProgress.status == "completed").all()
    }
    weak_concepts = []
    for prog, conc in learning_rows:
        prereq_ids = [
            rel.source_concept_id
            for rel in db.query(ConceptRelation).filter(ConceptRelation.target_concept_id == conc.id).all()
            if rel.source_concept_id not in completed_ids
        ]
        prereqs = (
            [{"id": p.id, "name": p.name} for p in db.query(Concept).filter(Concept.id.in_(prereq_ids)).limit(3).all()]
            if prereq_ids else []
        )
        weak_concepts.append({"id": conc.id, "name": conc.name, "field": conc.field or "", "unmastered_prerequisites": prereqs})

    lean_profile = aggregate_lean_analytics(db)
    return {
        "as_of": reviews_data["as_of"],
        "summary_counts": {
            "due_reviews": reviews_data["counts"]["due"],
            "wrong_archive": reviews_data["counts"]["wrong_archive"],
            "unreviewed_documents": len(unreviewed_chapters),
            "unfinished_attempts": len(unfinished_attempts),
            "weak_concepts": len(weak_concepts),
            "lean_locked_problems": lean_profile["problems_locked"],
            "lean_total_problems": lean_profile["problems_total"],
        },
        "due_reviews": due_items,
        "unreviewed_chapters": unreviewed_chapters,
        "unfinished_work": {
            "attempts": unfinished_attempts,
            "recent_conversations": recent_convs,
        },
        "weak_concepts": weak_concepts,
        "lean_analytics": lean_profile,
    }
