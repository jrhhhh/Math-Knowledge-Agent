"""Knowledge retrieval, historical/similar problems, audited sources, study notes, and prompt formatters."""
from __future__ import annotations

import re
import time

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.models.concept import Concept
from app.models.concept_alias import ConceptAlias
from app.models.knowledge_source import KnowledgeChunk, KnowledgeDocument
from app.models.problem import Problem
from app.models.problem_concept import ProblemConcept

_SEMANTIC_RETRIEVAL_CACHE: dict[tuple[int, int, str], tuple[float, list[tuple[int, float, str]]]] = {}
_SEMANTIC_CACHE_TTL = 300.0


def _ai():
    import app.api.ai as ai_mod
    return ai_mod


def safe_semantic_retrieve_concepts(
    db: Session,
    question: str,
    local_only: bool = False,
):
    """知识点语义检索（本地粗排 + 别名/词元打分优先，减少远程阻塞等待）。"""
    from app.ai.concept_matcher import rank_local_concepts

    normalized_question = "".join((question or "").lower().split())
    if not normalized_question:
        return []

    concepts = db.query(Concept).all()
    if not concepts:
        return []
    aliases = db.query(ConceptAlias).all()

    local_ranked = rank_local_concepts(concepts, aliases, question, limit=6)
    if local_ranked and local_ranked[0]["similarity"] >= 0.72:
        return local_ranked[:5]

    if local_only or len(normalized_question) <= 20:
        if not local_ranked:
            print("[AI] skipping semantic retrieval for short unmatched query")
        return local_ranked[:5]

    ai_mod = _ai()
    bind_key = id(db.get_bind())
    cache_key = (bind_key, ai_mod._knowledge_version, normalized_question[:240])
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
        semantic_matches = ai_mod.semantic_retrieve_concepts(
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
        print("[AI] semantic concept retrieval failed:", repr(exc))
        return local_ranked[:5]


def safe_search_similar_problems(
    db: Session,
    question: str,
    concept_ids: list[int],
):
    """历史相似题目检索；语义排序失败时回退到基于知识点召回的历史题目。"""
    try:
        return _ai().search_similar_problems(
            db=db,
            question=question,
            concept_ids=concept_ids,
            candidate_limit=10,
            result_limit=5,
            semantic=False,
        )
    except Exception as exc:
        print("[AI] similar problem search failed:", repr(exc))
        if not concept_ids:
            return []
        problems = (
            db.query(Problem, ProblemConcept)
            .join(ProblemConcept, Problem.id == ProblemConcept.problem_id)
            .filter(ProblemConcept.concept_id.in_(concept_ids))
            .order_by(ProblemConcept.importance.desc())
            .limit(5)
            .all()
        )
        return [
            {
                "id": problem.id,
                "title": problem.title,
                "content": problem.content,
                "solution": problem.solution,
                "difficulty": problem.difficulty,
                "score": relation.importance or 0,
                "similarity": None,
                "reason": "基于相关知识点召回",
            }
            for problem, relation in problems
        ]


def get_historical_problems(db: Session, matched_concepts, limit: int = 10):
    """根据知识点召回历史题目，按覆盖率、相似度与重要度综合排序。"""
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
        problem_relations = db.query(ProblemConcept).filter(ProblemConcept.concept_id == concept.id).all()
        for relation in problem_relations:
            problem = db.query(Problem).filter(Problem.id == relation.problem_id).first()
            if problem is None:
                continue
            importance = relation.importance if relation.importance is not None else 0
            if problem.id not in historical_problems:
                historical_problems[problem.id] = {
                    "id": problem.id,
                    "title": problem.title,
                    "content": problem.content,
                    "solution": problem.solution,
                    "difficulty": problem.difficulty,
                    "importance": importance,
                    "matched_concepts": [],
                }
            else:
                historical_problems[problem.id]["importance"] = max(historical_problems[problem.id]["importance"], importance)
            matches = historical_problems[problem.id]["matched_concepts"]
            existing = next((m for m in matches if m["concept_id"] == concept.id), None)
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

    problems = sorted(
        historical_problems.values(),
        key=lambda item: (item["score"], item["importance"], item["id"]),
        reverse=True,
    )
    return problems[:limit]


def format_historical_problems(
    problems,
    max_items: int = 8,
    max_content_length: int = 1500,
    max_solution_length: int = 2500,
):
    if not problems:
        return "暂无相关历史题目。"
    text_parts = []
    for problem in problems[:max_items]:
        content = (problem.get("content") or "")[:max_content_length]
        solution = (problem.get("solution") or "")[:max_solution_length]
        matched_names = ", ".join(item["concept_name"] for item in problem.get("matched_concepts", []))
        text_parts.append(
            f"\n题目 ID：\n{problem['id']}\n\n题目：\n{problem['title']}\n\n题目内容：\n{content}\n\n"
            f"已有解答：\n{solution}\n\n难度：\n{problem['difficulty']}\n\n知识点重要程度：\n{problem['importance']}\n\n"
            f"相关知识点：\n{matched_names}\n\n------------------------------\n"
        )
    return "\n".join(text_parts)


def retrieve_audited_sources(
    db: Session,
    question: str,
    matched_concepts: list[dict],
    limit: int = 8,
    include_unreviewed: bool = False,
    pinned_chunk_ids: list[int] | None = None,
) -> list[dict]:
    """Return approved textbook chunks by default; optionally include user-opted unreviewed drafts and pinned chunks."""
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
        parts.append(
            f"[S{item['chunk_id']}] {item['document_title']} · {item.get('chapter') or '未分章'} · 第 {item.get('page_start') or '?'} 页（{tag}{pin}）\n{item['content'][:1600]}"
        )
    return "\n".join(parts)


def format_similar_problems(
    problems,
    max_items: int = 5,
    max_content_length: int = 1500,
    max_solution_length: int = 2500,
):
    if not problems:
        return "暂无高度相似的历史题目。"
    text_parts = []
    for problem in problems[:max_items]:
        content = (problem.get("content") or "")[:max_content_length]
        solution = (problem.get("solution") or "")[:max_solution_length]
        text_parts.append(
            f"\n历史相似题 ID：\n{problem['id']}\n\n题目：\n{problem['title']}\n\n题目内容：\n{content}\n\n"
            f"已有解答：\n{solution}\n\n难度：\n{problem.get('difficulty')}\n\n知识点召回分数：\n{problem.get('score')}\n\n"
            f"语义相似度：\n{problem.get('similarity')}\n\n相似原因：\n{problem.get('reason')}\n\n------------------------------\n"
        )
    return "\n".join(text_parts)


def format_graph_nodes(graph_nodes):
    if not graph_nodes:
        return "暂无相关知识图谱信息。"
    return "\n".join(
        f"\n知识点：\n{node['name']}\n\n类型：\n{node['type']}\n\n描述：\n{node['description']}\n\n"
        f"领域：\n{node['field']}\n\n层级：\n{node['level']}\n\n"
        for node in graph_nodes
    )


def format_graph_relations(graph_relations):
    if not graph_relations:
        return "暂无相关知识关系。"
    return "\n".join(
        f"\n{relation['source']['name']}\n   -- {relation['relation']} -->\n{relation['target']['name']}\n\n"
        f"权重：\n{relation['weight']}\n\n"
        for relation in graph_relations
    )
