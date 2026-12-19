"""Local PDF import, reversible text revisions, and explicit source approval."""
import asyncio
from datetime import timedelta
from io import BytesIO
from pathlib import Path
import re
from typing import Literal
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from pypdf import PdfReader
from sqlalchemy import func, or_
from sqlalchemy.orm import Session
from app.ai.ocr_cleaner import clean_textbook_ocr
from app.api.knowledge import get_db, document_response
from app.core.time_utils import utcnow_naive
from app.models.knowledge_source import KnowledgeDocument,KnowledgeChunk
from app.models.chunk_revision import ChunkRevision

router=APIRouter(prefix='/textbooks',tags=['Textbooks'])
UPLOAD_DIR=Path(__file__).resolve().parents[2]/'uploads'/'textbooks'
MAX_BYTES=50*1024*1024
STATUSES={'draft','unreviewed','approved','rejected'}

def extract_pages(data):
    if not data.startswith(b'%PDF-'):raise HTTPException(422,detail='请选择有效 PDF 文件')
    try:
        reader=PdfReader(BytesIO(data))
        if reader.is_encrypted:raise HTTPException(422,detail='暂不支持加密 PDF，请先提供可读取副本')
        if not 1<=len(reader.pages)<=1000:raise HTTPException(422,detail='PDF 应为 1 至 1000 页')
        pages=[];total=0
        for page in reader.pages:
            stream=page.get_contents()
            if stream is not None and len(stream.get_data())>10*1024*1024:raise HTTPException(422,detail='单页内容过大，请拆分后导入')
            content=(page.extract_text() or '').strip()
            total+=len(content)
            if len(content)>100000 or total>3000000:raise HTTPException(422,detail='提取文本过长，请分章导入')
            pages.append(content)
        return pages
    except HTTPException:raise
    except Exception:raise HTTPException(422,detail='PDF 无法解析，请检查文件是否损坏')

def store_pdf(data,pages,title,course,chapter,db):
    name=uuid4().hex+'.pdf';UPLOAD_DIR.mkdir(parents=True,exist_ok=True);path=UPLOAD_DIR/name
    document=KnowledgeDocument(title=title.strip(),course=course.strip(),chapter=chapter.strip(),source_uri='upload://'+name,review_status='draft')
    try:
        path.write_bytes(data);db.add(document);db.flush()
        for number,content in enumerate(pages,1):
            chunk=KnowledgeChunk(document_id=document.id,page_start=number,page_end=number,heading=chapter.strip() or f'第 {number} 页',content=content,chunk_type='explanation',review_status='unreviewed');db.add(chunk);db.flush()
            db.add(ChunkRevision(chunk_id=chunk.id,content=content,heading=chunk.heading,review_status='unreviewed',reason='PDF 首次提取；需与原页核对'))
        db.commit();db.refresh(document)
    except Exception:
        db.rollback();path.unlink(missing_ok=True);raise
    return {**document_response(document,len(pages)),'empty_pages':sum(not x for x in pages),'message':'导入完成，尚未审核；请对照原页校对公式与文本。'}

@router.post('/upload')
async def upload_pdf(request:Request,title:str=Query(min_length=1,max_length=240),course:str=Query(min_length=1,max_length=160),chapter:str=Query(default='',max_length=160),db:Session=Depends(get_db)):
    if not title.strip() or not course.strip():raise HTTPException(422,detail='标题和课程不能为空')
    data=bytearray()
    async for part in request.stream():
        if len(data)+len(part)>MAX_BYTES:raise HTTPException(413,detail='PDF 不可超过 50 MB，请分章导入')
        data.extend(part)
    pages=await asyncio.to_thread(extract_pages,bytes(data))
    return store_pdf(bytes(data),pages,title,course,chapter,db)

def original_path(document):
    match=re.fullmatch(r'upload://([a-f0-9]{32}\.pdf)',document.source_uri or '')
    return UPLOAD_DIR/match.group(1) if match else None

@router.get('/{document_id}')
def get_textbook(document_id:int,db:Session=Depends(get_db)):
    document=db.query(KnowledgeDocument).filter_by(id=document_id).first()
    if not document:raise HTTPException(404,detail='教材不存在')
    chunks=db.query(KnowledgeChunk).filter_by(document_id=document_id).order_by(KnowledgeChunk.page_start,KnowledgeChunk.id).all();path=original_path(document)
    return {**document_response(document,len(chunks)),'has_original':bool(path and path.is_file()),'chunks':[{'id':x.id,'page_start':x.page_start,'heading':x.heading,'content':x.content,'review_status':x.review_status} for x in chunks]}

@router.get('/{document_id}/file')
def read_original(document_id:int,db:Session=Depends(get_db)):
    document=db.query(KnowledgeDocument).filter_by(id=document_id).first()
    if not document:raise HTTPException(404,detail='教材不存在')
    path=original_path(document)
    if not path or not path.is_file():raise HTTPException(404,detail='暂无已上传的原文件，请通过导入 PDF 附加原稿')
    return FileResponse(path,media_type='application/pdf',headers={'Content-Disposition':'inline; filename="textbook.pdf"'})

@router.put('/{document_id}')
def edit_document(document_id:int,payload:dict,db:Session=Depends(get_db)):
    document=db.query(KnowledgeDocument).filter_by(id=document_id).first()
    if not document:raise HTTPException(404,detail='教材不存在')
    values={}
    for key,limit in [('title',240),('course',160),('chapter',160)]:
        if key in payload:
            value=str(payload[key] or '').strip()
            if len(value)>limit or (key!='chapter' and not value):raise HTTPException(422,detail=f'{key} 内容无效')
            values[key]=value
    status=payload.get('review_status',document.review_status)
    if status not in STATUSES:raise HTTPException(422,detail='审核状态无效')
    for key,value in values.items():setattr(document,key,value)
    document.review_status=status;db.commit();return document_response(document)

@router.put('/chunks/{chunk_id}')
def edit_chunk(chunk_id:int,payload:dict,db:Session=Depends(get_db)):
    chunk=db.query(KnowledgeChunk).filter_by(id=chunk_id).first()
    if not chunk:raise HTTPException(404,detail='片段不存在')
    content=str(payload.get('content',chunk.content));heading=str(payload.get('heading',chunk.heading) or '')
    status=payload.get('review_status','unreviewed')
    if status not in STATUSES or len(content)>100000 or len(heading)>240:raise HTTPException(422,detail='片段内容或审核状态无效')
    if status=='approved' and not content.strip():raise HTTPException(422,detail='空文本不能标为已审核，请对照原页补录')
    if not db.query(ChunkRevision).filter_by(chunk_id=chunk_id).first():db.add(ChunkRevision(chunk_id=chunk_id,content=chunk.content,heading=chunk.heading,review_status=chunk.review_status,reason='编辑前原文'))
    chunk.content=content;chunk.heading=heading;chunk.review_status=status
    db.add(ChunkRevision(chunk_id=chunk.id,content=content,heading=heading,review_status=status,reason=str(payload.get('reason') or '用户校对')[:240]));db.commit()
    return {'id':chunk.id,'content':chunk.content,'heading':chunk.heading,'review_status':chunk.review_status}

@router.get('/chunks/{chunk_id}/revisions')
def chunk_revisions(chunk_id:int,db:Session=Depends(get_db)):
    return {'items':[{'id':x.id,'content':x.content,'heading':x.heading,'review_status':x.review_status,'reason':x.reason,'created_at':x.created_at.isoformat()} for x in db.query(ChunkRevision).filter_by(chunk_id=chunk_id).order_by(ChunkRevision.id.desc()).all()]}


class BatchChunkReview(BaseModel):
    chunk_ids: list[int] | None = Field(default=None, max_length=200)
    page_from: int | None = Field(default=None, ge=1)
    page_to: int | None = Field(default=None, ge=1)
    only_status: Literal['draft', 'unreviewed', 'approved', 'rejected'] | None = None
    review_status: Literal['approved', 'unreviewed', 'rejected']
    reason: str = Field(default='批量核对', max_length=240)


class OcrCleanPreviewRequest(BaseModel):
    text: str = Field(max_length=100000)
    mode: Literal['unicode', 'latex'] = 'unicode'


class BatchOcrCleanRequest(BaseModel):
    chunk_ids: list[int] | None = Field(default=None, max_length=200)
    page_from: int | None = Field(default=None, ge=1)
    page_to: int | None = Field(default=None, ge=1)
    only_status: Literal['draft', 'unreviewed', 'approved', 'rejected'] | None = None
    mode: Literal['unicode', 'latex'] = 'unicode'
    dry_run: bool = False
    reason: str = Field(default='批量 OCR 清洗', max_length=240)


_INITIAL_IMPORT_REASONS = {'PDF 首次提取；需与原页核对', '编辑前原文'}


def _resolve_target_chunks(
    document_id: int,
    chunk_ids: list[int] | None,
    page_from: int | None,
    page_to: int | None,
    only_status: str | None,
    db: Session,
) -> list[KnowledgeChunk]:
    has_ids = bool(chunk_ids)
    has_range = page_from is not None or page_to is not None
    if not has_ids and not has_range:
        raise HTTPException(422, detail='请提供 chunk_ids 或页码区间 page_from / page_to')
    if has_ids:
        unique_ids = list(dict.fromkeys(chunk_ids or []))
        chunks = db.query(KnowledgeChunk).filter(
            KnowledgeChunk.document_id == document_id,
            KnowledgeChunk.id.in_(unique_ids),
        ).order_by(KnowledgeChunk.page_start.asc(), KnowledgeChunk.id.asc()).all()
        if len(chunks) != len(unique_ids):
            raise HTTPException(422, detail='部分片段不存在或不属于当前教材')
        if only_status:
            chunks = [c for c in chunks if c.review_status == only_status]
        return chunks

    start = page_from or 1
    end = page_to or start
    if end < start:
        raise HTTPException(422, detail='结束页码不能小于起始页码')
    query = db.query(KnowledgeChunk).filter(
        KnowledgeChunk.document_id == document_id,
        KnowledgeChunk.page_start >= start,
        KnowledgeChunk.page_start <= end,
    )
    if only_status:
        query = query.filter(KnowledgeChunk.review_status == only_status)
    chunks = query.order_by(KnowledgeChunk.page_start.asc(), KnowledgeChunk.id.asc()).limit(201).all()
    if len(chunks) > 200:
        raise HTTPException(422, detail='单次批量操作最多支持 200 段，请缩小页码区间')
    return chunks


def build_review_summary(document_id: int, db: Session) -> dict:
    rows = db.query(KnowledgeChunk.id, KnowledgeChunk.page_start, KnowledgeChunk.heading, KnowledgeChunk.review_status, KnowledgeChunk.content).filter_by(document_id=document_id).all()
    total = len(rows)
    approved = sum(1 for _, _, _, status, _ in rows if status == 'approved')
    rejected = sum(1 for _, _, _, status, _ in rows if status == 'rejected')
    draft = sum(1 for _, _, _, status, _ in rows if status == 'draft')
    unreviewed = sum(1 for _, _, _, status, _ in rows if status == 'unreviewed')
    empty = sum(1 for _, _, _, _, content in rows if not (content or '').strip())
    pages = [p for _, p, _, _, _ in rows if p]
    progress_percent = round(approved / total * 100, 1) if total else 0.0

    chunk_meta = {cid: (p, heading or '') for cid, p, heading, _, _ in rows}
    chunk_ids = list(chunk_meta)
    recent_activity = []
    today_revisions = 0
    last_reviewed_page = None
    last_reviewed_chunk_id = None
    last_reviewed_at = None
    if chunk_ids:
        cutoff_24h = utcnow_naive() - timedelta(hours=24)
        revs = db.query(ChunkRevision).filter(
            ChunkRevision.chunk_id.in_(chunk_ids),
            ~ChunkRevision.reason.in_(_INITIAL_IMPORT_REASONS),
        ).order_by(ChunkRevision.created_at.desc(), ChunkRevision.id.desc()).limit(50).all()
        today_revisions = sum(1 for r in revs if r.created_at and r.created_at >= cutoff_24h)
        if revs:
            latest = revs[0]
            last_reviewed_chunk_id = latest.chunk_id
            last_reviewed_page = chunk_meta.get(latest.chunk_id, (None, ''))[0]
            last_reviewed_at = latest.created_at.isoformat() if latest.created_at else None
        for r in revs[:8]:
            p, heading = chunk_meta.get(r.chunk_id, (None, ''))
            recent_activity.append({
                'revision_id': r.id,
                'chunk_id': r.chunk_id,
                'page_start': p,
                'heading': r.heading or heading,
                'review_status': r.review_status,
                'reason': r.reason or '用户校对',
                'created_at': r.created_at.isoformat() if r.created_at else None,
            })

    return {
        'document_id': document_id,
        'total': total,
        'approved': approved,
        'unreviewed': unreviewed,
        'draft': draft,
        'rejected': rejected,
        'empty': empty,
        'progress_percent': progress_percent,
        'page_min': min(pages) if pages else 1,
        'page_max': max(pages) if pages else 1,
        'last_reviewed_page': last_reviewed_page,
        'last_reviewed_chunk_id': last_reviewed_chunk_id,
        'last_reviewed_at': last_reviewed_at,
        'today_revisions': today_revisions,
        'recent_activity': recent_activity,
    }


@router.post('/clean-preview')
def preview_ocr_cleanup(payload: OcrCleanPreviewRequest):
    return clean_textbook_ocr(payload.text, mode=payload.mode)


@router.get('/{document_id}/review-summary')
def review_summary(document_id: int, db: Session = Depends(get_db)):
    document = db.query(KnowledgeDocument).filter_by(id=document_id).first()
    if not document:
        raise HTTPException(404, detail='教材不存在')
    return build_review_summary(document_id, db)


@router.get('/{document_id}/chunks')
def list_textbook_chunks(
    document_id: int,
    status: str | None = Query(default=None),
    q: str = Query(default='', max_length=200),
    empty_only: bool = Query(default=False),
    page_from: int | None = Query(default=None, ge=1),
    page_to: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=60, ge=1, le=200),
    db: Session = Depends(get_db),
):
    document = db.query(KnowledgeDocument).filter_by(id=document_id).first()
    if not document:
        raise HTTPException(404, detail='教材不存在')
    page_from_val = page_from if isinstance(page_from, int) else None
    page_to_val = page_to if isinstance(page_to, int) else None
    if page_from_val is not None and page_to_val is not None and page_to_val < page_from_val:
        raise HTTPException(422, detail='结束页码不能小于起始页码')
    query = db.query(KnowledgeChunk).filter_by(document_id=document_id)
    if status and status in STATUSES:
        query = query.filter(KnowledgeChunk.review_status == status)
    if empty_only:
        query = query.filter(func.trim(func.coalesce(KnowledgeChunk.content, '')) == '')
    if page_from_val is not None:
        query = query.filter(KnowledgeChunk.page_start >= page_from_val)
    if page_to_val is not None:
        query = query.filter(KnowledgeChunk.page_start <= page_to_val)
    terms = [term for term in q.strip().split() if term][:6]
    for term in terms:
        pattern = f'%{term}%'
        query = query.filter(or_(KnowledgeChunk.content.ilike(pattern), KnowledgeChunk.heading.ilike(pattern)))
    total = query.count()
    rows = query.order_by(KnowledgeChunk.page_start.asc(), KnowledgeChunk.id.asc()).offset(offset).limit(limit).all()
    return {
        'document_id': document_id,
        'total': total,
        'offset': offset,
        'limit': limit,
        'summary': build_review_summary(document_id, db),
        'items': [
            {
                'id': x.id,
                'page_start': x.page_start,
                'page_end': x.page_end,
                'heading': x.heading or '',
                'review_status': x.review_status,
                'is_empty': not (x.content or '').strip(),
                'preview': ' '.join((x.content or '').split())[:120],
            }
            for x in rows
        ],
    }


@router.post('/{document_id}/chunks/batch-review')
def batch_review_chunks(document_id: int, payload: BatchChunkReview, db: Session = Depends(get_db)):
    document = db.query(KnowledgeDocument).filter_by(id=document_id).first()
    if not document:
        raise HTTPException(404, detail='教材不存在')
    chunks = _resolve_target_chunks(document_id, payload.chunk_ids, payload.page_from, payload.page_to, payload.only_status, db)
    reason = (payload.reason or '批量核对').strip()[:240]
    updated = 0
    updated_ids = []
    skipped_empty_pages = []
    for chunk in chunks:
        if payload.review_status == 'approved' and not (chunk.content or '').strip():
            skipped_empty_pages.append(chunk.page_start)
            continue
        if chunk.review_status == payload.review_status:
            continue
        if not db.query(ChunkRevision).filter_by(chunk_id=chunk.id).first():
            db.add(ChunkRevision(chunk_id=chunk.id, content=chunk.content, heading=chunk.heading, review_status=chunk.review_status, reason='编辑前原文'))
        chunk.review_status = payload.review_status
        db.add(ChunkRevision(chunk_id=chunk.id, content=chunk.content, heading=chunk.heading, review_status=payload.review_status, reason=reason))
        updated += 1
        updated_ids.append(chunk.id)
    db.commit()
    return {
        'matched': len(chunks),
        'updated': updated,
        'updated_ids': updated_ids,
        'skipped_empty_pages': skipped_empty_pages,
        'summary': build_review_summary(document_id, db),
    }


@router.post('/{document_id}/chunks/batch-clean')
def batch_clean_chunks(document_id: int, payload: BatchOcrCleanRequest, db: Session = Depends(get_db)):
    document = db.query(KnowledgeDocument).filter_by(id=document_id).first()
    if not document:
        raise HTTPException(404, detail='教材不存在')
    chunks = _resolve_target_chunks(document_id, payload.chunk_ids, payload.page_from, payload.page_to, payload.only_status, db)
    reason = (payload.reason or f'批量 OCR 清洗（{payload.mode}）').strip()[:240]
    modified = 0
    total_fixes = 0
    changed_pages = []
    updated_chunks = []
    rule_totals: dict[str, int] = {}

    for chunk in chunks:
        if not (chunk.content or '').strip():
            continue
        cleaned = clean_textbook_ocr(chunk.content, mode=payload.mode)
        if not cleaned['changed']:
            continue
        modified += 1
        total_fixes += cleaned['total_fixes']
        changed_pages.append(chunk.page_start)
        for k, v in cleaned['counts'].items():
            rule_totals[k] = rule_totals.get(k, 0) + v
        if not payload.dry_run:
            if not db.query(ChunkRevision).filter_by(chunk_id=chunk.id).first():
                db.add(ChunkRevision(chunk_id=chunk.id, content=chunk.content, heading=chunk.heading, review_status=chunk.review_status, reason='编辑前原文'))
            chunk.content = cleaned['cleaned']
            db.add(ChunkRevision(chunk_id=chunk.id, content=chunk.content, heading=chunk.heading, review_status=chunk.review_status, reason=reason))
            updated_chunks.append({'id': chunk.id, 'page_start': chunk.page_start, 'content': chunk.content})

    if not payload.dry_run and modified:
        db.commit()
    return {
        'matched': len(chunks),
        'modified': modified,
        'total_fixes': total_fixes,
        'changed_pages': changed_pages,
        'rule_totals': rule_totals,
        'dry_run': payload.dry_run,
        'updated_chunks': updated_chunks,
        'summary': build_review_summary(document_id, db),
    }
