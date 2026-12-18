from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.concept import Concept
from app.models.concept_relation import ConceptRelation
from app.models.concept_alias import ConceptAlias
from app.models.concept_learning_progress import ConceptLearningProgress

router = APIRouter(
    prefix="/concepts",
    tags=["Concepts"]
)


class AliasRequest(BaseModel):
    alias: str


class RelationUpdateRequest(BaseModel):
    relation: str | None = Field(default=None, min_length=1, max_length=40)
    weight: float | None = Field(default=None, ge=0.0, le=1.0)
    reverse: bool = False


ALLOWED_RELATION_TYPES = {
    "prerequisite",
    "supports",
    "defines",
    "property_of",
    "uses",
    "equivalent_to",
    "generalizes",
    "specializes",
    "related",
}


class LearningProgressRequest(BaseModel):
    status: str = Field(pattern="^(learning|completed)$")
    profile_id: str = Field(default="local", min_length=1, max_length=80)


def get_db():

    db = SessionLocal()

    try:
        yield db

    finally:
        db.close()



@router.post("/")
def create_concept(
    name: str,
    description: str,
    field: str,
    db: Session = Depends(get_db)
):
    name = name.strip()
    description = description.strip()
    field = field.strip()
    if not name or not field:
        raise HTTPException(status_code=422, detail="知识点名称和领域不能为空。")

    # Keep repeated imports, retries, and smoke tests from creating visually
    # identical nodes for the same logical concept.
    existing = db.query(Concept).filter(
        Concept.name == name,
        Concept.field == field,
    ).order_by(Concept.id.asc()).first()
    if existing is not None:
        return existing

    concept = Concept(
        name=name,
        description=description,
        field=field
    )

    db.add(concept)

    db.commit()

    db.refresh(concept)

    return concept



@router.get("/")
def get_concepts(
    db: Session = Depends(get_db)
):

    return db.query(Concept).all()


@router.get("/search")
def search_concepts(q: str = Query(default="", max_length=120), limit: int = Query(default=12, ge=1, le=100), db: Session = Depends(get_db), concept_type: str | None = None, offset: int = 0):
    """Search persisted concepts without asking the model to regenerate a graph."""
    query = db.query(Concept)
    term = q.strip()
    if term:
        pattern = f"%{term}%"
        query = query.filter(
            (Concept.name.ilike(pattern))
            | (Concept.description.ilike(pattern))
            | (Concept.field.ilike(pattern))
            | (ConceptAlias.alias.ilike(pattern))
        )
    if concept_type:
        query = query.filter(Concept.type == concept_type)
    query = query.outerjoin(ConceptAlias, ConceptAlias.concept_id == Concept.id).distinct()
    total = query.count()
    concepts = query.order_by(Concept.level.asc(), Concept.name.asc()).offset(offset).limit(limit).all()
    return {
        "query": term,
        "type": concept_type,
        "offset": offset,
        "limit": limit,
        "items": [
            {
                "id": item.id,
                "name": item.name,
                "type": item.type,
                "field": item.field,
                "description": item.description,
            }
            for item in concepts
        ],
        "total": total,
    }


@router.get("/{concept_id}/network")
def get_concept_network(concept_id: int, db: Session = Depends(get_db)):
    """Return one persisted concept and its directly connected network."""
    concept = db.query(Concept).filter(Concept.id == concept_id).first()
    if concept is None:
        raise HTTPException(status_code=404, detail="Concept not found")
    relations = db.query(ConceptRelation).filter(
        (ConceptRelation.source_concept_id == concept_id)
        | (ConceptRelation.target_concept_id == concept_id)
    ).all()
    node_ids = {concept_id}
    for relation in relations:
        node_ids.update((relation.source_concept_id, relation.target_concept_id))
    nodes = db.query(Concept).filter(Concept.id.in_(node_ids)).order_by(Concept.level.asc(), Concept.id.asc()).all()
    return {
        "focus_id": concept_id,
        "nodes": [{"id": item.id, "name": item.name, "type": item.type, "field": item.field, "description": item.description} for item in nodes],
        "edges": [{"source": item.source_concept_id, "target": item.target_concept_id, "relation": item.relation, "weight": item.weight} for item in relations],
    }


@router.get("/learning-progress")
def get_learning_progress(profile_id: str = "local", db: Session = Depends(get_db)):
    items = db.query(ConceptLearningProgress).filter(ConceptLearningProgress.profile_id == profile_id).order_by(ConceptLearningProgress.updated_at.desc()).all()
    completed_ids = [item.concept_id for item in items if item.status == "completed"]
    total_concepts = db.query(Concept).count()
    next_concepts = db.query(Concept).filter(~Concept.id.in_(completed_ids)).order_by(Concept.level.asc(), Concept.id.asc()).limit(3).all()
    return {
        "profile_id": profile_id,
        "items": [
            {
                "concept_id": item.concept_id,
                "status": item.status,
                "updated_at": item.updated_at.isoformat(),
                "completed_at": item.completed_at.isoformat() if item.completed_at else None,
            }
            for item in items
        ],
        "completed_concept_ids": completed_ids,
        "summary": {
            "completed": len(completed_ids),
            "total": total_concepts,
            "percent": round((len(completed_ids) / total_concepts * 100) if total_concepts else 0),
            "next_concepts": [{"id": item.id, "name": item.name, "type": item.type} for item in next_concepts],
        },
    }


@router.put("/{concept_id}/learning-progress")
def set_learning_progress(concept_id: int, request: LearningProgressRequest, db: Session = Depends(get_db)):
    if db.query(Concept).filter(Concept.id == concept_id).first() is None:
        raise HTTPException(status_code=404, detail="Concept not found")
    item = db.query(ConceptLearningProgress).filter(
        ConceptLearningProgress.profile_id == request.profile_id,
        ConceptLearningProgress.concept_id == concept_id,
    ).first()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if item is None:
        item = ConceptLearningProgress(profile_id=request.profile_id, concept_id=concept_id, status=request.status)
        db.add(item)
    else:
        item.status = request.status
    item.completed_at = now if request.status == "completed" else None
    item.updated_at = now
    db.commit()
    db.refresh(item)
    return {
        "concept_id": item.concept_id,
        "profile_id": item.profile_id,
        "status": item.status,
        "updated_at": item.updated_at.isoformat(),
        "completed_at": item.completed_at.isoformat() if item.completed_at else None,
    }


@router.post("/{concept_id}/aliases")
def add_concept_alias(concept_id: int, request: AliasRequest, db: Session = Depends(get_db)):
    concept = db.query(Concept).filter(Concept.id == concept_id).first()
    alias = request.alias.strip()
    if concept is None:
        raise HTTPException(status_code=404, detail="Concept not found")
    if not alias:
        raise HTTPException(status_code=400, detail="alias 不能为空。")
    existing = db.query(ConceptAlias).filter(ConceptAlias.alias == alias).first()
    if existing is not None:
        if existing.concept_id == concept_id:
            return {"id": existing.id, "concept_id": concept_id, "alias": existing.alias}
        raise HTTPException(status_code=409, detail="该别名已绑定到其他知识点。")
    item = ConceptAlias(concept_id=concept_id, alias=alias)
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"id": item.id, "concept_id": item.concept_id, "alias": item.alias}


@router.get("/{concept_id}/aliases")
def get_concept_aliases(concept_id: int, db: Session = Depends(get_db)):
    concept = db.query(Concept).filter(Concept.id == concept_id).first()
    if concept is None:
        raise HTTPException(status_code=404, detail="Concept not found")
    return {
        "concept": {"id": concept.id, "name": concept.name},
        "aliases": [
            {"id": item.id, "alias": item.alias}
            for item in db.query(ConceptAlias).filter(ConceptAlias.concept_id == concept_id).all()
        ],
    }
@router.delete("/{concept_id}")
def delete_concept(
    concept_id: int,
    db: Session = Depends(get_db)
):

    concept = db.query(Concept).filter(
        Concept.id == concept_id
    ).first()


    if concept is None:
        return {
            "message": "Concept not found"
        }


    db.delete(concept)

    db.commit()


    return {
        "message": "Deleted successfully"
    }

@router.get("/graph")
def get_concept_graph(
    db: Session = Depends(get_db)
):
    concepts = db.query(Concept).all()

    relations = db.query(ConceptRelation).all()

    nodes = []

    for concept in concepts:
        nodes.append({
            "id": concept.id,
            "name": concept.name,
            "type": concept.type,
            "description": concept.description,
            "field": concept.field,
            "level": concept.level
        })

    edges = []

    for relation in relations:
        edges.append({
            "source": relation.source_concept_id,
            "target": relation.target_concept_id,
            "relation": relation.relation,
            "weight": relation.weight
        })

    return {
        "nodes": nodes,
        "edges": edges
    }

@router.get("/{concept_id}")
def get_concept(
    concept_id: int,
    db: Session = Depends(get_db)
):

    concept = db.query(Concept).filter(
        Concept.id == concept_id
    ).first()


    if concept is None:
        return {
            "message": "Concept not found"
        }


    return concept

@router.get("/{concept_id}/relations")
def get_concept_relations(
    concept_id: int,
    db: Session = Depends(get_db)
):
    concept = db.query(Concept).filter(
        Concept.id == concept_id
    ).first()

    if concept is None:
        return {
            "message": "Concept not found"
        }

    relations = db.query(ConceptRelation).filter(
        (ConceptRelation.source_concept_id == concept_id)
        |
        (ConceptRelation.target_concept_id == concept_id)
    ).all()

    prerequisites = []
    next_concepts = []
    related = []

    for relation in relations:

        if relation.source_concept_id == concept_id:

            target = db.query(Concept).filter(
                Concept.id == relation.target_concept_id
            ).first()

            if target is None:
                continue

            item = {
                "id": target.id,
                "relation_id": relation.id,
                "direction": "out",
                "name": target.name,
                "type": target.type,
                "relation": relation.relation,
                "weight": relation.weight
            }

            if relation.relation == "prerequisite":
                next_concepts.append(item)

            else:
                related.append(item)

        else:

            source = db.query(Concept).filter(
                Concept.id == relation.source_concept_id
            ).first()

            if source is None:
                continue

            item = {
                "id": source.id,
                "relation_id": relation.id,
                "direction": "in",
                "name": source.name,
                "type": source.type,
                "relation": relation.relation,
                "weight": relation.weight
            }

            if relation.relation == "prerequisite":
                prerequisites.append(item)

            else:
                related.append(item)

    return {
        "concept": {
            "id": concept.id,
            "name": concept.name,
            "type": concept.type
        },
        "prerequisites": prerequisites,
        "next_concepts": next_concepts,
        "related": related
    }


@router.patch("/relations/{relation_id}")
def update_concept_relation(relation_id: int, request: RelationUpdateRequest, db: Session = Depends(get_db)):
    rel = db.query(ConceptRelation).filter(ConceptRelation.id == relation_id).first()
    if rel is None:
        raise HTTPException(status_code=404, detail="关系记录不存在")
    if request.relation is not None:
        rel_type = request.relation.strip()
        if rel_type not in ALLOWED_RELATION_TYPES:
            raise HTTPException(status_code=422, detail=f"不支持的关系类型：{rel_type}")
        rel.relation = rel_type
    if request.weight is not None:
        rel.weight = float(request.weight)
    if request.reverse:
        rel.source_concept_id, rel.target_concept_id = rel.target_concept_id, rel.source_concept_id
    db.commit()
    db.refresh(rel)
    return {
        "id": rel.id,
        "source_concept_id": rel.source_concept_id,
        "target_concept_id": rel.target_concept_id,
        "relation": rel.relation,
        "weight": rel.weight,
    }


@router.delete("/relations/{relation_id}")
def delete_concept_relation(relation_id: int, db: Session = Depends(get_db)):
    rel = db.query(ConceptRelation).filter(ConceptRelation.id == relation_id).first()
    if rel is None:
        raise HTTPException(status_code=404, detail="关系记录不存在")
    db.delete(rel)
    db.commit()
    return {"deleted": relation_id}

@router.get("/{concept_id}/prerequisites")
def get_prerequisites(
    concept_id: int,
    db: Session = Depends(get_db)
):
    concept = db.query(Concept).filter(
        Concept.id == concept_id
    ).first()

    if concept is None:
        return {
            "message": "Concept not found"
        }

    visited = set()
    result = []

    def traverse(current_id: int, depth: int):
        relations = db.query(ConceptRelation).filter(
            ConceptRelation.target_concept_id == current_id,
            ConceptRelation.relation == "prerequisite"
        ).all()

        for relation in relations:

            prerequisite_id = relation.source_concept_id

            if prerequisite_id in visited:
                continue

            visited.add(prerequisite_id)

            prerequisite = db.query(Concept).filter(
                Concept.id == prerequisite_id
            ).first()

            if prerequisite is None:
                continue

            result.append({
                "id": prerequisite.id,
                "name": prerequisite.name,
                "type": prerequisite.type,
                "depth": depth,
                "weight": relation.weight
            })

            traverse(
                prerequisite.id,
                depth + 1
            )

    traverse(
        concept_id,
        1
    )

    return {
        "concept": {
            "id": concept.id,
            "name": concept.name,
            "type": concept.type
        },
        "prerequisites": result
    }


@router.get("/{concept_id}/learning-path")
def get_learning_path(concept_id: int, max_depth: int = 4, db: Session = Depends(get_db)):
    """Return a deterministic prerequisite-first path for one concept.

    The graph can contain imperfect imported relations, so cycles are detected
    and reported instead of recursing forever. The target itself is always the
    final step, which makes the result directly usable by the learning UI.
    """
    max_depth = min(max(1, max_depth), 8)
    concept = db.query(Concept).filter(Concept.id == concept_id).first()
    if concept is None:
        raise HTTPException(status_code=404, detail="Concept not found")

    concepts = {item.id: item for item in db.query(Concept).all()}
    parent_relations = {}
    for relation in db.query(ConceptRelation).filter(ConceptRelation.relation == "prerequisite").all():
        parent_relations.setdefault(relation.target_concept_id, []).append(relation)
    for relations in parent_relations.values():
        relations.sort(key=lambda item: (-float(item.weight or 0), item.source_concept_id))

    visited, visiting, steps = set(), set(), []
    cycle_detected = False

    def visit(current_id: int, depth: int):
        nonlocal cycle_detected
        if current_id in visiting:
            cycle_detected = True
            return
        if current_id in visited or depth > max_depth:
            return
        visiting.add(current_id)
        for relation in parent_relations.get(current_id, []):
            visit(relation.source_concept_id, depth + 1)
        visiting.remove(current_id)
        visited.add(current_id)
        current = concepts.get(current_id)
        if current is not None and current_id != concept_id:
            steps.append({
                "id": current.id,
                "name": current.name,
                "type": current.type,
                "depth": depth,
                "stage": "foundation" if depth > 1 else "bridge",
            })

    visit(concept_id, 0)
    steps.append({
        "id": concept.id,
        "name": concept.name,
        "type": concept.type,
        "depth": 0,
        "stage": "focus",
    })
    from app.models.problem import Problem
    from app.models.problem_concept import ProblemConcept
    from app.models.problem_attempt import ProblemAttempt
    from app.api.learning import review_state
    grouped = {}
    for attempt in db.query(ProblemAttempt).all():
        grouped.setdefault(attempt.problem_id, []).append(attempt)
    priorities = {'needs_review': 0, 'unverified': 1, 'hinted_complete': 2, 'independent_complete': 3, 'stable': 4}
    for step in steps:
        rows = db.query(Problem).join(ProblemConcept, ProblemConcept.problem_id == Problem.id).filter(ProblemConcept.concept_id == step['id']).order_by(Problem.id).all()
        problems = []
        for problem in rows:
            state = review_state(grouped.get(problem.id, []))
            problems.append({'id':problem.id,'title':problem.title,'state':state['state'] if state else 'unverified'})
        step['problems'] = problems
        step['current_state'] = min((x['state'] for x in problems), key=lambda x:priorities[x]) if problems else 'unverified'
        relations = [relation for target in visited for relation in parent_relations.get(target, []) if relation.source_concept_id == step['id']]
        step['relation_ids'] = [relation.id for relation in relations]
        targets = [concepts[relation.target_concept_id].name for relation in relations if relation.target_concept_id in concepts]
        step['reason'] = ('这是当前目标知识点，需通过作答确认理解。' if step['id'] == concept_id else '已保存的前置关系表明，它是“' + '、'.join(dict.fromkeys(targets)) + '”的基础。')
        if step['current_state'] == 'needs_review':
            step['reason'] += ' 关联练习的最新审核存在错误，建议优先补学。'
        elif not problems:
            step['reason'] += ' 当前没有关联练习，可先学习概念；不据此认定掌握。'
    recommendation = next((step for step in steps if step['current_state'] == 'needs_review'), None) or next((step for step in steps if step['current_state'] != 'stable'), steps[-1])
    return {
        "concept": {"id": concept.id, "name": concept.name, "type": concept.type},
        "steps": steps,
        "cycle_detected": cycle_detected,
        "max_depth": max_depth,
        "recommended_concept_id": recommendation['id'],
    }
