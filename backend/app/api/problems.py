from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.lean_check import check_locked_signature_syntax, validate_locked_signature
from app.database import SessionLocal
from app.models.problem import Problem
from app.models.problem_source import ProblemSource
from app.models.knowledge_source import KnowledgeChunk, KnowledgeDocument
from app.models.concept_exercise import ConceptExerciseDraft


router = APIRouter(
    prefix="/problems",
    tags=["Problems"]
)


class FormalStatementUpdate(BaseModel):
    formal_statement: str = Field(default="", max_length=4000)
    formal_theorem_name: str | None = Field(default=None, max_length=120)
    formal_imports: str = Field(default="", max_length=2000)
    locked: bool = True


class ProblemFromTemplateRequest(BaseModel):
    template_id: str = Field(min_length=1, max_length=120)
    allow_duplicate: bool = False


class FormalizeCandidatesRequest(BaseModel):
    problem_ids: list[int] | None = None
    limit: int = Field(default=8, ge=1, le=20)
    use_llm: bool = False


def get_db():

    db = SessionLocal()

    try:
        yield db

    finally:
        db.close()



@router.post("/")
def create_problem(
    problem: dict,
    db: Session = Depends(get_db)
):

    new_problem = Problem(
        title=problem["title"],
        content=problem["content"],
        solution=problem.get("solution"),
        difficulty=problem.get("difficulty"),
        formal_statement=problem.get("formal_statement"),
        formal_theorem_name=problem.get("formal_theorem_name"),
        formal_imports=problem.get("formal_imports"),
        formal_status=problem.get("formal_status") or "none",
    )

    db.add(new_problem)
    db.commit()
    db.refresh(new_problem)

    return new_problem



@router.get("/")
def get_problems(
    db: Session = Depends(get_db)
):

    problems = db.query(Problem).order_by(Problem.id.asc()).all()
    generations = {draft.problem_id: {
        "draft_id": draft.id, "concept_id": draft.concept_id,
        "origin": "ai_generated", "mathematical_verification": "unverified"
    } for draft in db.query(ConceptExerciseDraft).filter(ConceptExerciseDraft.problem_id.is_not(None)).all()}
    return [{
        "id": problem.id,
        "title": problem.title,
        "content": problem.content,
        "solution": problem.solution,
        "difficulty": problem.difficulty,
        "formal_statement": problem.formal_statement,
        "formal_theorem_name": problem.formal_theorem_name,
        "formal_imports": problem.formal_imports or "",
        "formal_status": problem.formal_status or "none",
        "created_at": problem.created_at.isoformat() if problem.created_at else None,
        "generation": generations.get(problem.id),
        "sources": [{"chunk_id": source.chunk_id, "page_start": chunk.page_start, "page_end": chunk.page_end,
                      "document_title": document.title, "chapter": document.chapter, "relation": source.relation}
                     for source, chunk, document in db.query(ProblemSource, KnowledgeChunk, KnowledgeDocument)
                     .join(KnowledgeChunk, KnowledgeChunk.id == ProblemSource.chunk_id)
                     .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
                     .filter(ProblemSource.problem_id == problem.id).all()]
    } for problem in problems]

@router.delete("/{problem_id}")
def delete_problem(
    problem_id: int,
    db: Session = Depends(get_db)
):

    problem = db.query(Problem).filter(
        Problem.id == problem_id
    ).first()


    if problem is None:
        raise HTTPException(
            status_code=404,
            detail="Problem not found"
        )


    db.delete(problem)
    db.commit()


    return {
        "message": "Problem deleted successfully"
    }
@router.put("/{problem_id}")
def update_problem(
    problem_id: int,
    problem: dict,
    db: Session = Depends(get_db)
):

    existing_problem = db.query(Problem).filter(
        Problem.id == problem_id
    ).first()


    if existing_problem is None:
        raise HTTPException(
            status_code=404,
            detail="Problem not found"
        )


    existing_problem.title = problem.get(
        "title",
        existing_problem.title
    )

    existing_problem.content = problem.get(
        "content",
        existing_problem.content
    )

    existing_problem.solution = problem.get(
        "solution",
        existing_problem.solution
    )

    existing_problem.difficulty = problem.get(
        "difficulty",
        existing_problem.difficulty
    )
    for field in ("formal_statement", "formal_theorem_name", "formal_imports", "formal_status"):
        if field in problem:
            setattr(existing_problem, field, problem[field])


    db.commit()
    db.refresh(existing_problem)


    return existing_problem


@router.put("/{problem_id}/formal-statement")
def update_formal_statement(
    problem_id: int,
    payload: FormalStatementUpdate,
    db: Session = Depends(get_db),
):
    problem = db.query(Problem).filter(Problem.id == problem_id).first()
    if problem is None:
        raise HTTPException(status_code=404, detail="Problem not found")

    statement = (payload.formal_statement or "").strip()
    if not payload.locked or not statement:
        problem.formal_statement = None
        problem.formal_theorem_name = None
        problem.formal_imports = None
        problem.formal_status = "none"
        db.commit()
        db.refresh(problem)
        return {
            "id": problem.id,
            "formal_statement": None,
            "formal_theorem_name": None,
            "formal_imports": "",
            "formal_status": "none",
            "signature_checked": False,
        }

    try:
        normalized_header, thm_name = validate_locked_signature(
            statement,
            theorem_name=payload.formal_theorem_name,
            imports=payload.formal_imports or "",
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    syntax_result = check_locked_signature_syntax(
        normalized_header,
        theorem_name=thm_name,
        imports=payload.formal_imports or "",
    )
    problem.formal_statement = normalized_header
    problem.formal_theorem_name = thm_name
    problem.formal_imports = (payload.formal_imports or "").strip() or None
    problem.formal_status = "locked"
    db.commit()
    db.refresh(problem)
    return {
        "id": problem.id,
        "formal_statement": problem.formal_statement,
        "formal_theorem_name": problem.formal_theorem_name,
        "formal_imports": problem.formal_imports or "",
        "formal_status": problem.formal_status,
        "signature_checked": bool(syntax_result.get("signature_checked")),
        "signature_check_note": syntax_result.get("reason"),
    }


@router.post("/from-lean-template")
def create_problem_from_lean_template(
    payload: ProblemFromTemplateRequest,
    db: Session = Depends(get_db),
):
    from app.ai.lean_check import LOCKED_LEAN_TEMPLATES

    tmpl = LOCKED_LEAN_TEMPLATES.get(payload.template_id.strip())
    if not tmpl:
        raise HTTPException(status_code=422, detail=f"未找到 Lean 锁定模板：{payload.template_id}")
    if not payload.allow_duplicate:
        existing = db.query(Problem).filter(Problem.formal_theorem_name == tmpl["theorem_name"]).first()
        if existing is not None:
            return {
                "already_exists": True,
                "id": existing.id,
                "title": existing.title,
                "formal_theorem_name": existing.formal_theorem_name,
                "formal_status": existing.formal_status or "none",
            }
    new_problem = Problem(
        title=tmpl["title"],
        content=tmpl["statement_zh"],
        solution=tmpl["reference_proof_body"],
        difficulty=tmpl.get("difficulty") or "基础",
        formal_statement=tmpl["formal_statement"],
        formal_theorem_name=tmpl["theorem_name"],
        formal_imports=tmpl.get("imports") or None,
        formal_status="locked",
    )
    db.add(new_problem)
    db.commit()
    db.refresh(new_problem)
    return {
        "already_exists": False,
        "id": new_problem.id,
        "title": new_problem.title,
        "content": new_problem.content,
        "difficulty": new_problem.difficulty,
        "formal_statement": new_problem.formal_statement,
        "formal_theorem_name": new_problem.formal_theorem_name,
        "formal_imports": new_problem.formal_imports or "",
        "formal_status": new_problem.formal_status,
    }


def _match_builtin_template(title: str, content: str) -> dict | None:
    from app.ai.lean_check import LOCKED_LEAN_TEMPLATES

    text = f"{title} {content}"
    rules: tuple[tuple[tuple[str, ...], str], ...] = (
        (("√2", "有理数"), "analysis_sqrt2_irrational"),
        (("sqrt{2}", "有理数"), "analysis_sqrt2_irrational"),
        (("一致连续", "柯西"), "analysis_uniform_cont_cauchy"),
        (("Egorov",), "measure_egorov_uniform"),
        (("Lusin", "不可省略"), "measure_ae_eq_trans_measurable"),
        (("Lusin", "可测的条件"), "measure_ae_eq_trans_measurable"),
        (("Lusin",), "measure_subadditivity_two"),
        (("可测", "补"), "measure_measurable_union_compl"),
        (("紧集", "连续"), "topology_compact_image"),
        (("紧性", "连续"), "topology_compact_image"),
        (("开集原像",), "topology_open_preimage"),
        (("Hausdorff", "紧"), "topology_compact_is_closed_t2"),
        (("凸集", "交"), "optim_convex_inter"),
        (("局部极小", "凸"), "optim_convex_local_min_global"),
        (("夹逼",), "analysis_squeeze_theorem"),
        (("1+2+", "n(n+1)"), "nat_sum_step"),
        (("逆反", "等价"), "contrapositive_iff"),
        (("逆否", "等价"), "contrapositive_iff"),
        (("逆反",), "contrapositive_imp"),
        (("逆否",), "contrapositive_imp"),
        (("反证法",), "contradiction_equiv"),
        (("直接法",), "direct_proof_chain"),
    )
    for keywords, tid in rules:
        if all(kw in text for kw in keywords) and tid in LOCKED_LEAN_TEMPLATES:
            return LOCKED_LEAN_TEMPLATES[tid]
    return None


@router.post("/formalize-candidates")
def formalize_problem_candidates(
    payload: FormalizeCandidatesRequest,
    db: Session = Depends(get_db),
):
    from app.ai.lean_review import draft_locked_signature

    query = db.query(Problem).filter((Problem.formal_status.is_(None)) | (Problem.formal_status != "locked"))
    if payload.problem_ids:
        query = query.filter(Problem.id.in_(payload.problem_ids))
    problems = query.order_by(Problem.id.asc()).limit(payload.limit).all()
    items: list[dict] = []
    for prob in problems:
        matched = _match_builtin_template(prob.title or "", prob.content or "")
        if matched is not None:
            items.append({
                "problem_id": prob.id, "title": prob.title, "source": "template_match",
                "template_id": matched["id"], "theorem_name": matched["theorem_name"],
                "formal_statement": matched["formal_statement"], "imports": matched.get("imports") or "",
                "backtranslation_zh": matched["statement_zh"], "signature_checked": True,
                "warning": "匹配自内置已验证模板，请核对与原题完全等价后手动点击锁定。",
            })
        elif payload.use_llm:
            try:
                draft = draft_locked_signature(question=f"{prob.title}\n{prob.content}")
                items.append({"problem_id": prob.id, "title": prob.title, "source": "ai_draft", **draft})
            except Exception as exc:
                items.append({"problem_id": prob.id, "title": prob.title, "source": "unmatched", "formal_statement": "", "imports": "", "backtranslation_zh": "", "signature_checked": False, "warning": f"AI 起草失败：{exc}"})
        else:
            items.append({"problem_id": prob.id, "title": prob.title, "source": "unmatched", "formal_statement": "", "imports": "", "backtranslation_zh": "", "signature_checked": False, "warning": "未命中内置模板，可勾选“启用 AI 起草”或手动编写。"})
    return {"items": items, "total": len(items), "auto_locked": False}
