"""Durable, context-aware conversations built on the existing Math Agent engine."""
from __future__ import annotations

import asyncio
import json
import queue
import re
import threading
from datetime import datetime, timezone
from uuid import uuid4
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.conversation import Conversation, ConversationMessage, MessageConcept
from app.models.concept import Concept
from app.models.knowledge_source import KnowledgeChunk, KnowledgeDocument
from app.models.study_note import StudyNote
from app.api.ai import AskRequest, _ask_impl, classify_ai_error, RequestCancelledError, set_task_status
from app.ai.agent_controller import plan_next_action

SUMMARY_CHAR_BUDGET = 4800
HISTORY_CHAR_BUDGET = 12000
MAX_RECENT_MESSAGES = 24
ANCHOR_BUCKETS = ("definitions", "symbols", "lemmas", "open_questions", "rejected_paths")
ANCHOR_LABELS = {
    "definitions": "已确立定义/假设",
    "symbols": "符号约定",
    "lemmas": "已证引理/结论",
    "open_questions": "未解决疑问",
    "rejected_paths": "已否定路径",
}


router = APIRouter(prefix="/conversations", tags=["Conversations"])


class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=160)
    topic: str | None = Field(default=None, max_length=160)


class ConversationUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    topic: str | None = Field(default=None, max_length=160)


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=12000)
    agent_mode: bool = False
    agent_parameters: dict = Field(default_factory=dict)
    teaching_mode: Literal["explain", "hint"] = "explain"
    automatic_verification: bool = False
    deep_thinking: bool = False
    explain_with_model: bool = False
    retry_user_message_id: int | None = None
    edit_message_id: int | None = None
    include_unreviewed_drafts: bool | None = None
    include_study_notes: bool | None = None
    pinned_concept_ids: list[int] | None = Field(default=None, max_length=20)
    pinned_chunk_ids: list[int] | None = Field(default=None, max_length=20)
    pinned_note_ids: list[int] | None = Field(default=None, max_length=20)


class ConversationContextUpdate(BaseModel):
    include_unreviewed_drafts: bool | None = None
    include_study_notes: bool | None = None
    pinned_concept_ids: list[int] | None = Field(default=None, max_length=20)
    pinned_chunk_ids: list[int] | None = Field(default=None, max_length=20)
    pinned_note_ids: list[int] | None = Field(default=None, max_length=20)
    anchors: dict[str, list[str]] | None = None


def _default_context() -> dict:
    return {
        "include_unreviewed_drafts": False,
        "include_study_notes": True,
        "pinned_concept_ids": [],
        "pinned_chunk_ids": [],
        "pinned_note_ids": [],
        "anchors": {bucket: [] for bucket in ANCHOR_BUCKETS},
        "custom_anchors": False,
    }


def load_conversation_context(conversation: Conversation) -> dict:
    base = _default_context()
    if conversation.context_json:
        try:
            raw = json.loads(conversation.context_json)
            if isinstance(raw, dict):
                base["include_unreviewed_drafts"] = bool(raw.get("include_unreviewed_drafts", False))
                base["include_study_notes"] = bool(raw.get("include_study_notes", True))
                for key in ("pinned_concept_ids", "pinned_chunk_ids", "pinned_note_ids"):
                    vals = raw.get(key) or []
                    if isinstance(vals, list):
                        seen: set[int] = set()
                        clean: list[int] = []
                        for v in vals:
                            try:
                                iv = int(v)
                            except (TypeError, ValueError):
                                continue
                            if iv > 0 and iv not in seen:
                                seen.add(iv)
                                clean.append(iv)
                        base[key] = clean[:20]
                raw_anchors = raw.get("anchors") or {}
                if isinstance(raw_anchors, dict):
                    base["anchors"] = {
                        bucket: [str(x).strip()[:280] for x in (raw_anchors.get(bucket) or []) if str(x).strip()][:8]
                        for bucket in ANCHOR_BUCKETS
                    }
                base["custom_anchors"] = bool(raw.get("custom_anchors", False))
        except (ValueError, TypeError):
            pass
    return base


def save_conversation_context(conversation: Conversation, ctx: dict):
    conversation.context_json = json.dumps(ctx, ensure_ascii=False)


def serialize_context_detail(conversation: Conversation, db: Session) -> dict:
    ctx = load_conversation_context(conversation)
    concepts = []
    if ctx["pinned_concept_ids"]:
        rows = db.query(Concept).filter(Concept.id.in_(ctx["pinned_concept_ids"])).all()
        by_id = {c.id: c for c in rows}
        concepts = [
            {"id": by_id[cid].id, "name": by_id[cid].name, "type": by_id[cid].type, "field": by_id[cid].field}
            for cid in ctx["pinned_concept_ids"]
            if cid in by_id
        ]
    chunks = []
    if ctx["pinned_chunk_ids"]:
        rows = db.query(KnowledgeChunk, KnowledgeDocument).join(
            KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id
        ).filter(KnowledgeChunk.id.in_(ctx["pinned_chunk_ids"])).all()
        by_id = {chunk.id: (chunk, doc) for chunk, doc in rows}
        chunks = [
            {
                "id": cid,
                "document_id": by_id[cid][1].id,
                "document_title": by_id[cid][1].title,
                "page_start": by_id[cid][0].page_start,
                "heading": by_id[cid][0].heading or "",
                "review_status": by_id[cid][0].review_status,
            }
            for cid in ctx["pinned_chunk_ids"]
            if cid in by_id
        ]
    notes = []
    if ctx["pinned_note_ids"]:
        rows = db.query(StudyNote).filter(StudyNote.id.in_(ctx["pinned_note_ids"])).all()
        by_id = {n.id: n for n in rows}
        notes = [
            {"id": nid, "title": by_id[nid].title, "course": by_id[nid].course}
            for nid in ctx["pinned_note_ids"]
            if nid in by_id
        ]
    msgs = db.query(ConversationMessage).filter_by(conversation_id=conversation.id).order_by(ConversationMessage.id.asc()).all()
    history_chars = sum(len(m.content or "") for m in msgs)
    return {
        **ctx,
        "pinned_concepts": concepts,
        "pinned_chunks": chunks,
        "pinned_notes": notes,
        "budget": {
            "summary_limit": SUMMARY_CHAR_BUDGET,
            "history_limit": HISTORY_CHAR_BUDGET,
            "total_limit": SUMMARY_CHAR_BUDGET + HISTORY_CHAR_BUDGET,
            "history_chars": history_chars,
            "used_chars": min(SUMMARY_CHAR_BUDGET + HISTORY_CHAR_BUDGET, history_chars + len(conversation.summary or "")),
            "message_count": len(msgs),
        },
    }


def _effective_context_args(conversation: Conversation, payload: MessageCreate) -> dict:
    ctx = load_conversation_context(conversation)
    return {
        "include_unreviewed_drafts": ctx["include_unreviewed_drafts"] if payload.include_unreviewed_drafts is None else bool(payload.include_unreviewed_drafts),
        "include_study_notes": ctx["include_study_notes"] if payload.include_study_notes is None else bool(payload.include_study_notes),
        "pinned_concept_ids": ctx["pinned_concept_ids"] if payload.pinned_concept_ids is None else list(dict.fromkeys(payload.pinned_concept_ids))[:20],
        "pinned_chunk_ids": ctx["pinned_chunk_ids"] if payload.pinned_chunk_ids is None else list(dict.fromkeys(payload.pinned_chunk_ids))[:20],
        "pinned_note_ids": ctx["pinned_note_ids"] if payload.pinned_note_ids is None else list(dict.fromkeys(payload.pinned_note_ids))[:20],
    }


def ask_request(payload: MessageCreate, prompt: str, conversation: Conversation | None = None) -> AskRequest:
    automatic = False
    if payload.automatic_verification and payload.teaching_mode == "explain":
        planned = plan_next_action(payload.content, evidence=[], iterations=0, parameters=payload.agent_parameters)
        automatic = planned["action"] in {"exact_arithmetic", "exact_calculus", "symbolic_math", "polynomial_identity", "lean_check"}
    ctx_args = _effective_context_args(conversation, payload) if conversation is not None else {
        "include_unreviewed_drafts": bool(payload.include_unreviewed_drafts),
        "include_study_notes": True if payload.include_study_notes is None else bool(payload.include_study_notes),
        "pinned_concept_ids": list(payload.pinned_concept_ids or []),
        "pinned_chunk_ids": list(payload.pinned_chunk_ids or []),
        "pinned_note_ids": list(payload.pinned_note_ids or []),
    }
    return AskRequest(
        question=prompt,
        current_question=payload.content,
        agent_mode=(payload.agent_mode or automatic) and payload.teaching_mode != "hint",
        agent_parameters=payload.agent_parameters,
        teaching_mode=payload.teaching_mode,
        deep_thinking=payload.deep_thinking and payload.teaching_mode != "hint",
        explain_with_model=bool(payload.explain_with_model) and payload.teaching_mode != "hint",
        **ctx_args,
    )


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def serialize_message(message: ConversationMessage):
    return {
        "id": message.id, "conversation_id": message.conversation_id, "role": message.role,
        "content": message.content, "status": message.status, "answer_id": message.answer_id,
        "request_id": message.request_id, "created_at": message.created_at.isoformat(),
        "metadata": json.loads(message.metadata_json) if message.metadata_json else None,
    }


def serialize_conversation(item: Conversation, message_count: int | None = None):
    return {
        "id": item.id, "title": item.title, "topic": item.topic, "summary": item.summary,
        "created_at": item.created_at.isoformat(), "updated_at": item.updated_at.isoformat(),
        "message_count": message_count,
    }


def get_conversation_or_404(conversation_id: int, db: Session):
    item = db.query(Conversation).filter(Conversation.id == conversation_id).first()
    if item is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return item


def extract_structured_memory(messages: list[ConversationMessage]) -> dict[str, list[str]]:
    """Deterministically extract 5 mathematical memory buckets from prior turns without extra LLM calls."""
    buckets: dict[str, list[str]] = {bucket: [] for bucket in ANCHOR_BUCKETS}
    seen: dict[str, set[str]] = {bucket: set() for bucket in ANCHOR_BUCKETS}

    def push(bucket: str, text: str):
        clean = " ".join(text.strip().lstrip("-*•#0123456789.、）) ").split())[:220]
        if len(clean) < 4:
            return
        key = clean.casefold()
        if key in seen[bucket] or len(buckets[bucket]) >= 6:
            return
        seen[bucket].add(key)
        buckets[bucket].append(clean)

    for message in messages:
        content = message.content or ""
        lines = [line.strip() for line in re.split(r"[\n。；;]+", content) if line.strip()]
        for line in lines:
            if any(token in line for token in ("定义", "假设", "设 ", "已知", "条件：", "前提")):
                if message.role == "user" or len(line) <= 180:
                    push("definitions", line)
            if any(token in line for token in ("记作", "记 ", "表示", "符号", "令 ")) and any(sym in line for sym in ("=", "\\", "∈", "⊆", "→", "∀", "∃", "x", "f", "n", "ε")):
                push("symbols", line)
            if message.role == "assistant" and any(token in line for token in ("结论", "因此", "从而", "故", "引理", "定理", "证毕", "由此可得")):
                push("lemmas", line)
            if any(token in line for token in ("反例", "不成立", "错误", "无法推出", "不能", "否定", "失效", "排除")):
                push("rejected_paths", line)
            if message.role == "user" and ("?" in line or "？" in line or any(token in line for token in ("为什么", "如何", "是否", "怎么", "待解决"))):
                push("open_questions", line)
    return buckets


def format_structured_summary(anchors: dict[str, list[str]], older_digest: list[str]) -> str:
    sections = []
    for bucket in ANCHOR_BUCKETS:
        items = anchors.get(bucket) or []
        if items:
            sections.append(f"【{ANCHOR_LABELS[bucket]}】\n" + "\n".join(f"- {item}" for item in items))
    if older_digest:
        sections.append("【早期对话要点】\n" + "\n".join(older_digest))
    return "\n\n".join(sections)[:SUMMARY_CHAR_BUDGET]


def refresh_summary(conversation: Conversation, db: Session):
    """Maintain a structured 5-bucket rolling memory plus bounded digest of older turns."""
    messages = db.query(ConversationMessage).filter(ConversationMessage.conversation_id == conversation.id).order_by(ConversationMessage.id.asc()).all()
    ctx = load_conversation_context(conversation)
    if not messages:
        if not ctx.get("custom_anchors"):
            ctx["anchors"] = {bucket: [] for bucket in ANCHOR_BUCKETS}
            save_conversation_context(conversation, ctx)
        conversation.summary = None
        return
    if not ctx.get("custom_anchors"):
        ctx["anchors"] = extract_structured_memory(messages)
        save_conversation_context(conversation, ctx)
    older = messages[:-8]
    digest = []
    for message in older[-16:]:
        label = "用户" if message.role == "user" else "助手"
        compact = " ".join(message.content.split())[:280]
        if compact:
            digest.append(f"{label}：{compact}")
    summary = format_structured_summary(ctx["anchors"], digest)
    conversation.summary = summary or None


def truncate_messages_after(conversation_id: int, after_message_id: int, db: Session) -> int:
    """Remove all messages created after a specific user message when retrying or editing."""
    subsequent_ids = [
        message_id
        for (message_id,) in db.query(ConversationMessage.id).filter(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.id > after_message_id,
        ).all()
    ]
    if not subsequent_ids:
        return 0
    db.query(MessageConcept).filter(MessageConcept.message_id.in_(subsequent_ids)).delete(synchronize_session=False)
    db.query(ConversationMessage).filter(ConversationMessage.id.in_(subsequent_ids)).delete(synchronize_session=False)
    db.flush()
    return len(subsequent_ids)


def build_context_prompt(conversation: Conversation, newest: str, db: Session, exclude_message_id: int | None = None):
    query = db.query(ConversationMessage).filter(ConversationMessage.conversation_id == conversation.id)
    if exclude_message_id is not None:
        query = query.filter(ConversationMessage.id != exclude_message_id)
    candidates = query.order_by(ConversationMessage.id.desc()).limit(MAX_RECENT_MESSAGES).all()
    # Dynamic character-budget allocation: keep newest full turns first instead of hard-clipping at 8x1800.
    selected: list[str] = []
    used_chars = 0
    for item in candidates:
        text = (item.content or "").strip()
        if not text:
            continue
        label = "用户" if item.role == "user" else "助手"
        remaining = HISTORY_CHAR_BUDGET - used_chars
        if remaining <= 120:
            break
        snippet = text if len(text) <= remaining else text[:remaining] + "…"
        selected.append(f"{label}：{snippet}")
        used_chars += len(snippet)
    selected.reverse()
    summary = (conversation.summary or "").strip()
    if not summary:
        ctx = load_conversation_context(conversation)
        summary = format_structured_summary(ctx["anchors"], [])
    summary_text = summary or "（这是对话的开始）"
    recent_text = "\n\n".join(selected) or "（暂无历史消息）"
    return (
        "你是 Math Agent，一名严谨、善于教学的数学助手。请延续同一段对话，"
        "把‘继续’、‘这一步’等指代与上下文准确关联。不要复述以下上下文，不要编造已证明结论。\n\n"
        f"【结构化对话记忆】\n{summary_text}\n\n【最近对话（按预算动态保留 {len(selected)} 条）】\n{recent_text}\n\n"
        f"【用户最新问题】\n{newest}\n\n"
        "请直接给出结构清晰的数学回答；若是证明或推导，说明使用的条件和每一步依据。"
    )


def persist_answer(conversation: Conversation, user_message: ConversationMessage, result: dict, db: Session):
    assistant = ConversationMessage(
        conversation_id=conversation.id, role="assistant", content=result.get("answer", ""),
        status="completed", answer_id=result.get("answer_id"), request_id=result.get("request_id"),
        metadata_json=json.dumps({key: result.get(key) for key in (
            "answer_source", "answer_quality", "knowledge_graph", "formula_fixes",
            "agent_tool_evidence", "knowledge_sources", "study_notes_used", "context_used", "concepts",
            "teaching_mode", "answer_steps", "reasoning_content", "deep_thinking",
            "generation_elapsed_seconds", "degradation", "cache_hit",
        )}, ensure_ascii=False),
    )
    db.add(assistant)
    conversation.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    if conversation.title == "新的数学对话":
        conversation.title = user_message.content.strip().replace("\n", " ")[:42]
    db.flush()
    for item in result.get("concepts") or []:
        concept_id = item.get("id")
        if concept_id and db.query(Concept).filter(Concept.id == concept_id).first():
            db.add(MessageConcept(message_id=assistant.id, concept_id=concept_id, relevance=round(float(item.get("similarity", 1)) * 100)))
    refresh_summary(conversation, db)
    db.commit()
    db.refresh(assistant)
    return assistant


@router.post("", status_code=201)
def create_conversation(payload: ConversationCreate, db: Session = Depends(get_db)):
    item = Conversation(title=(payload.title or "新的数学对话").strip(), topic=payload.topic)
    db.add(item)
    db.commit()
    db.refresh(item)
    return serialize_conversation(item, 0)


@router.get("")
def list_conversations(db: Session = Depends(get_db), q: str | None = Query(default=None, max_length=120)):
    counts = dict(
        db.query(ConversationMessage.conversation_id, func.count(ConversationMessage.id))
        .group_by(ConversationMessage.conversation_id)
        .all()
    )
    query = db.query(Conversation).order_by(Conversation.updated_at.desc())
    q_text = q.strip() if isinstance(q, str) else ""
    if q_text:
        pattern = f"%{q_text}%"
        matched_msg_cids = [
            cid for (cid,) in db.query(ConversationMessage.conversation_id)
            .filter(ConversationMessage.content.ilike(pattern))
            .distinct()
            .all()
        ]
        filters = [Conversation.title.ilike(pattern), Conversation.topic.ilike(pattern)]
        if matched_msg_cids:
            filters.append(Conversation.id.in_(matched_msg_cids))
        query = query.filter(or_(*filters))
    saved_items = []
    for item in query.all():
        message_count = counts.get(item.id, 0)
        if message_count:
            saved_items.append(serialize_conversation(item, message_count))
    return {"items": saved_items}


@router.get("/{conversation_id}/export")
def export_conversation_markdown(conversation_id: int, db: Session = Depends(get_db)):
    item = get_conversation_or_404(conversation_id, db)
    messages = db.query(ConversationMessage).filter_by(conversation_id=item.id).order_by(ConversationMessage.id.asc()).all()
    ctx = load_conversation_context(item)
    source_labels = {
        "symbolic_math_tool": "SymPy 符号验算",
        "symbolic_math_guided": "SymPy 验算 · 分步推导",
        "exact_calculus_tool": "精确多项式计算",
        "polynomial_identity_tool": "多项式恒等式校验",
        "deepseek": "DeepSeek",
        "tutor_hint": "启发式提示",
        "local_fallback": "本地兜底",
    }
    lines = [
        f"# {item.title}",
        "",
        f"- **对话 ID**：`#{item.id}`",
        f"- **更新时间**：{item.updated_at.isoformat()} UTC",
        f"- **消息条数**：{len(messages)}",
    ]
    if item.topic:
        lines.append(f"- **主题**：{item.topic}")
    anchor_lines = []
    for bucket in ANCHOR_BUCKETS:
        entries = ctx.get("anchors", {}).get(bucket) or []
        if entries:
            anchor_lines.append(f"### {ANCHOR_LABELS[bucket]}")
            anchor_lines.extend(f"- {entry}" for entry in entries)
    if anchor_lines:
        lines.extend(["", "## 对话记忆锚点", "", *anchor_lines])
    lines.extend(["", "## 对话记录", ""])
    turn = 0
    for msg in messages:
        if msg.role == "user":
            turn += 1
            lines.extend([f"### 第 {turn} 轮 · 提问", "", msg.content.strip(), ""])
        else:
            meta = json.loads(msg.metadata_json) if msg.metadata_json else {}
            src = source_labels.get(meta.get("answer_source") or "", meta.get("answer_source") or "AI")
            lines.extend([f"#### 解答（{src}）", "", msg.content.strip(), ""])
            sources = meta.get("knowledge_sources") or []
            if sources:
                refs = "；".join(
                    f"[S{s.get('chunk_id')}] {s.get('document_title', '')} p.{s.get('page_start', '?')}"
                    for s in sources[:6]
                )
                lines.extend([f"> **参考教材出处**：{refs}", ""])
            tools = [t for t in (meta.get("agent_tool_evidence") or []) if t.get("status") in {"computed", "symbolically_verified"}]
            if tools:
                methods = "、".join(dict.fromkeys(str(t.get("method") or t.get("tool_name") or "tool") for t in tools))
                lines.extend([f"> **工具验证依据**：`{methods}`", ""])
            lines.append("---")
            lines.append("")
    md = "\n".join(lines).strip() + "\n"
    return Response(
        md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="math-conversation-{conversation_id}.md"'},
    )


@router.get("/{conversation_id}")
def get_conversation(conversation_id: int, db: Session = Depends(get_db)):
    item = get_conversation_or_404(conversation_id, db)
    messages = db.query(ConversationMessage).filter_by(conversation_id=item.id).order_by(ConversationMessage.id.asc()).all()
    return {
        "conversation": serialize_conversation(item, len(messages)),
        "context": serialize_context_detail(item, db),
        "messages": [serialize_message(message) for message in messages],
    }


@router.get("/{conversation_id}/context")
def get_conversation_context(conversation_id: int, db: Session = Depends(get_db)):
    item = get_conversation_or_404(conversation_id, db)
    return serialize_context_detail(item, db)


@router.put("/{conversation_id}/context")
def update_conversation_context(conversation_id: int, payload: ConversationContextUpdate, db: Session = Depends(get_db)):
    item = get_conversation_or_404(conversation_id, db)
    ctx = load_conversation_context(item)
    if payload.include_unreviewed_drafts is not None:
        ctx["include_unreviewed_drafts"] = bool(payload.include_unreviewed_drafts)
    if payload.include_study_notes is not None:
        ctx["include_study_notes"] = bool(payload.include_study_notes)
    for key in ("pinned_concept_ids", "pinned_chunk_ids", "pinned_note_ids"):
        val = getattr(payload, key)
        if val is not None:
            ctx[key] = list(dict.fromkeys(int(x) for x in val if int(x) > 0))[:20]
    if payload.anchors is not None:
        ctx["anchors"] = {
            bucket: [str(x).strip()[:280] for x in (payload.anchors.get(bucket) or []) if str(x).strip()][:8]
            for bucket in ANCHOR_BUCKETS
        }
        ctx["custom_anchors"] = True
    save_conversation_context(item, ctx)
    messages = db.query(ConversationMessage).filter_by(conversation_id=item.id).order_by(ConversationMessage.id.asc()).all()
    older_digest = [
        f"{'用户' if m.role == 'user' else '助手'}：{' '.join(m.content.split())[:280]}"
        for m in messages[:-8][-16:]
        if m.content.strip()
    ]
    item.summary = format_structured_summary(ctx["anchors"], older_digest) or None
    db.commit()
    db.refresh(item)
    return serialize_context_detail(item, db)


@router.post("/{conversation_id}/summary/refresh")
def rebuild_conversation_summary(conversation_id: int, db: Session = Depends(get_db)):
    item = get_conversation_or_404(conversation_id, db)
    ctx = load_conversation_context(item)
    ctx["custom_anchors"] = False
    save_conversation_context(item, ctx)
    refresh_summary(item, db)
    db.commit()
    db.refresh(item)
    return {"summary": item.summary, "context": serialize_context_detail(item, db)}


@router.patch("/{conversation_id}")
def update_conversation(conversation_id: int, payload: ConversationUpdate, db: Session = Depends(get_db)):
    item = get_conversation_or_404(conversation_id, db)
    if payload.title is not None:
        item.title = payload.title.strip()
    if payload.topic is not None:
        item.topic = payload.topic
    db.commit()
    db.refresh(item)
    return serialize_conversation(item)


@router.delete("/{conversation_id}")
def delete_conversation(conversation_id: int, db: Session = Depends(get_db)):
    item = get_conversation_or_404(conversation_id, db)
    message_ids = [message_id for (message_id,) in db.query(ConversationMessage.id).filter_by(conversation_id=item.id).all()]
    if message_ids:
        db.query(MessageConcept).filter(MessageConcept.message_id.in_(message_ids)).delete(synchronize_session=False)
    db.query(ConversationMessage).filter_by(conversation_id=item.id).delete(synchronize_session=False)
    db.delete(item)
    db.commit()
    return {"deleted": conversation_id}


@router.post("/{conversation_id}/messages")
def create_message(conversation_id: int, payload: MessageCreate, db: Session = Depends(get_db)):
    conversation = get_conversation_or_404(conversation_id, db)
    content = payload.content.strip()
    user_message = ConversationMessage(conversation_id=conversation.id, role="user", content=content,
                                      metadata_json=json.dumps({"teaching_mode": payload.teaching_mode, "deep_thinking": payload.deep_thinking}))
    db.add(user_message)
    db.commit()
    prompt = build_context_prompt(conversation, content, db, exclude_message_id=user_message.id)
    result = _ask_impl(ask_request(payload, prompt, conversation), db, request_id=uuid4().hex[:12])
    assistant = persist_answer(conversation, user_message, result, db)
    return {"user_message": serialize_message(user_message), "assistant_message": serialize_message(assistant), "result": result, "context": serialize_context_detail(conversation, db)}


def _resolve_target_user_message(conversation: Conversation, payload: MessageCreate, content: str, db: Session):
    meta = json.dumps({"teaching_mode": payload.teaching_mode, "deep_thinking": payload.deep_thinking})
    target_id = payload.edit_message_id or payload.retry_user_message_id
    if target_id is not None:
        user_message = db.query(ConversationMessage).filter(
            ConversationMessage.id == target_id,
            ConversationMessage.conversation_id == conversation.id,
            ConversationMessage.role == "user",
        ).first()
        if user_message is None:
            raise HTTPException(status_code=404, detail="未找到要重试或编辑的用户消息。")
        if payload.edit_message_id is not None:
            old_content = user_message.content
            user_message.content = content
            first_user = db.query(ConversationMessage).filter(
                ConversationMessage.conversation_id == conversation.id,
                ConversationMessage.role == "user",
            ).order_by(ConversationMessage.id.asc()).first()
            if first_user and first_user.id == user_message.id and (
                conversation.title == old_content.strip().replace("\n", " ")[:42] or conversation.title == "新的数学对话"
            ):
                conversation.title = content.replace("\n", " ")[:42]
        user_message.metadata_json = meta
        truncate_messages_after(conversation.id, user_message.id, db)
        refresh_summary(conversation, db)
        db.commit()
        db.refresh(user_message)
        return user_message, payload.retry_user_message_id is not None, payload.edit_message_id is not None
    user_message = ConversationMessage(
        conversation_id=conversation.id,
        role="user",
        content=content,
        status="completed",
        metadata_json=meta,
    )
    db.add(user_message)
    db.commit()
    db.refresh(user_message)
    return user_message, False, False


@router.post("/{conversation_id}/messages/stream")
async def stream_message(conversation_id: int, payload: MessageCreate, http_request: Request):
    async def events():
        db = SessionLocal()
        task = None
        cancel_event = threading.Event()
        sequence = 0
        user_message = None
        request_id = uuid4().hex[:12]
        def drain_queue(event_queue: queue.Queue):
            nonlocal sequence
            lines = []
            while not event_queue.empty():
                event_name, event_payload = event_queue.get_nowait()
                sequence += 1
                lines.append(f"id: {sequence}\nevent: {event_name}\ndata: {json.dumps(event_payload, ensure_ascii=False)}\n\n")
            return lines
        try:
            conversation = get_conversation_or_404(conversation_id, db)
            content = payload.content.strip()
            if not content:
                raise HTTPException(status_code=422, detail="问题不能为空。")
            user_message, reused, edited = _resolve_target_user_message(conversation, payload, content, db)
            sequence += 1
            user_payload = {**serialize_message(user_message), "reused": reused, "edited": edited}
            yield f"id: {sequence}\nevent: user\ndata: {json.dumps(user_payload, ensure_ascii=False)}\n\n"
            prompt = build_context_prompt(conversation, user_message.content, db, exclude_message_id=user_message.id)
            effective_payload = payload if payload.content.strip() == user_message.content else payload.model_copy(update={"content": user_message.content})
            event_queue: queue.Queue = queue.Queue()
            task = asyncio.create_task(asyncio.to_thread(
                _ask_impl,
                ask_request(effective_payload, prompt, conversation),
                db,
                lambda text: event_queue.put(("token", {"text": text})),
                request_id,
                cancel_event,
                progress_callback=lambda stage: event_queue.put(("progress", {"stage": stage})),
                reasoning_callback=lambda text: event_queue.put(("reasoning", {"text": text})),
            ))
            while not task.done():
                if await http_request.is_disconnected():
                    cancel_event.set()
                    break
                for frame in drain_queue(event_queue):
                    yield frame
                await asyncio.sleep(0.06)
            for frame in drain_queue(event_queue):
                yield frame
            if cancel_event.is_set():
                raise RequestCancelledError("对话生成已取消")
            result = await task
            assistant = persist_answer(conversation, user_message, result, db)
            sequence += 1
            payload_data = {
                "assistant_message": serialize_message(assistant),
                "result": result,
                "context": serialize_context_detail(conversation, db),
            }
            yield f"id: {sequence}\nevent: result\ndata: {json.dumps(payload_data, ensure_ascii=False)}\n\n"
        except Exception as exc:
            if isinstance(exc, RequestCancelledError):
                code, status, detail = "cancelled", "cancelled", "对话生成已取消"
            elif isinstance(exc, HTTPException):
                code, status, detail = "http_error", "failed", str(exc.detail)
            else:
                code, detail = classify_ai_error(exc)
                status = "failed"
            cancel_event.set()
            set_task_status(request_id, status, detail, str(exc), db=db)
            sequence += 1
            error_payload = {"detail": detail, "error_code": code, "user_message_id": user_message.id if user_message else None}
            yield f"id: {sequence}\nevent: error\ndata: {json.dumps(error_payload, ensure_ascii=False)}\n\n"
        finally:
            cancel_event.set()
            if task is not None and not task.done():
                try:
                    await asyncio.shield(task)
                except BaseException:
                    pass
            db.close()
    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
