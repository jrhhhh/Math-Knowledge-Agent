"""Knowledge graph expansion, AI related-graph candidate generation, validation, evidence review, and save workflow."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.ai.analyzer import primary_timeout
from app.ai.concept_matcher import RELATION_PRIORITY, find_concept_by_name_or_alias, normalize_relation
from app.core.time_utils import utcnow_naive
from app.database import get_db
from app.models.concept import Concept
from app.models.concept_alias import ConceptAlias
from app.models.concept_relation import ConceptRelation
from app.models.conversation import ConversationMessage
from app.models.graph_candidate import GraphCandidate
from app.models.graph_candidate_event import GraphCandidateEvent
from app.models.graph_evidence import GraphEvidence
from app.security import require_admin

router = APIRouter()


def _ai():
    import app.api.ai as ai_mod
    return ai_mod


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


def record_candidate_event(db: Session, candidate_id: int, action: str, detail: dict | None = None):
    db.add(GraphCandidateEvent(candidate_id=candidate_id, action=action, detail_json=json.dumps(detail or {}, ensure_ascii=False)))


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

    return _ai().generate_ai_related_graph(db, question, request.conversation_id, source_message_ids)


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
        raw = _ai().call_deepseek(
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
            raw = _ai().call_deepseek(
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
            semantic = _ai().validate_graph_semantics(graph)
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
    raw = _ai().call_deepseek(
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
    _ai().invalidate_answer_cache()
    return {"candidate_id": candidate.id, "status": candidate.status, "created_concepts": created_concepts, "created_relations": created_relations}


