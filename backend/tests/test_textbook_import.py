import unittest,tempfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject,NameObject,DecodedStreamObject
from app.database import Base
from app.api.textbooks import extract_pages,store_pdf,get_textbook,edit_chunk,chunk_revisions,read_original,edit_document
from app.models.chunk_revision import ChunkRevision
from app.models.knowledge_source import KnowledgeDocument
class TextbookImportTests(unittest.TestCase):
    def test_pdf_pages_start_unreviewed_and_edits_keep_original(self):
        writer=PdfWriter();page=writer.add_blank_page(300,400)
        font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
        page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
        content=DecodedStreamObject();content.set_data(b'BT /F1 12 Tf 30 300 Td (A implies B) Tj ET');page[NameObject('/Contents')]=writer._add_object(content)
        writer.add_blank_page(300,400);buf=BytesIO();writer.write(buf);data=buf.getvalue();pages=extract_pages(data)
        self.assertIn('A implies B',pages[0]);self.assertEqual(pages[1],'')
        engine=create_engine('sqlite:///:memory:');Base.metadata.create_all(engine);db=sessionmaker(bind=engine)()
        with tempfile.TemporaryDirectory() as root,patch('app.api.textbooks.UPLOAD_DIR',Path(root)):
            result=store_pdf(data,pages,'测试教材','测试课程','第1章',db);self.assertEqual(result['review_status'],'draft');self.assertEqual(result['empty_pages'],1)
            book=get_textbook(result['id'],db);self.assertTrue(book['has_original']);self.assertEqual(len(book['chunks']),2)
            chunk=book['chunks'][0];edit_chunk(chunk['id'],{'content':r'A\(\Rightarrow\)B','review_status':'approved'},db)
            revisions=chunk_revisions(chunk['id'],db)['items'];self.assertIn('A implies B',revisions[-1]['content']);self.assertEqual(len(revisions),2)
            with self.assertRaises(Exception):edit_chunk(book['chunks'][1]['id'],{'content':'','review_status':'approved'},db)
            edit_document(book['id'],{'review_status':'approved'},db);self.assertEqual(get_textbook(book['id'],db)['review_status'],'approved')
            response=read_original(book['id'],db);self.assertEqual(Path(response.path).read_bytes(),data)
            old=KnowledgeDocument(title='禁止路径',course='测试',source_uri='/etc/passwd');db.add(old);db.commit()
            with self.assertRaises(Exception):read_original(old.id,db)
        db.close()
    def test_invalid_pdf_is_rejected(self):
        for data in (b'not pdf',b'%PDF-broken'):
            with self.assertRaises(Exception):extract_pages(data)

    def test_review_summary_filter_and_batch_review_skip_empty_pages(self):
        from app.api.textbooks import BatchChunkReview, batch_review_chunks, list_textbook_chunks, review_summary
        from app.models.knowledge_source import KnowledgeChunk
        engine=create_engine('sqlite:///:memory:');Base.metadata.create_all(engine);db=sessionmaker(bind=engine)()
        doc=KnowledgeDocument(title='批量测试教材',course='数学分析',review_status='draft');db.add(doc);db.flush()
        other=KnowledgeDocument(title='另一本',course='代数学',review_status='draft');db.add(other);db.flush()
        c1=KnowledgeChunk(document_id=doc.id,page_start=1,page_end=1,heading='§1',content='实数完备性公理',review_status='unreviewed')
        c2=KnowledgeChunk(document_id=doc.id,page_start=2,page_end=2,heading='§2',content='   ',review_status='unreviewed')
        c3=KnowledgeChunk(document_id=other.id,page_start=1,page_end=1,heading='§1',content='群定义',review_status='unreviewed')
        db.add_all([c1,c2,c3]);db.commit()

        s0=review_summary(doc.id,db)
        self.assertEqual((s0['total'],s0['approved'],s0['empty']),(2,0,1))
        filtered=list_textbook_chunks(doc.id,status='unreviewed',q='',empty_only=True,offset=0,limit=20,db=db)
        self.assertEqual(filtered['total'],1)
        self.assertEqual(filtered['items'][0]['page_start'],2)

        with self.assertRaises(Exception):
            batch_review_chunks(doc.id,BatchChunkReview(chunk_ids=[c1.id,c3.id],review_status='approved'),db)

        res=batch_review_chunks(doc.id,BatchChunkReview(chunk_ids=[c1.id,c2.id],review_status='approved',reason='核对完成'),db)
        self.assertEqual(res['updated'],1)
        self.assertEqual(res['skipped_empty_pages'],[2])
        self.assertEqual(res['summary']['approved'],1)
        self.assertEqual(res['summary']['progress_percent'],50.0)
        self.assertEqual(len(chunk_revisions(c1.id,db)['items']),2)
        db.close()

    def test_ocr_cleaner_page_range_batch_and_progress_activity(self):
        from app.ai.ocr_cleaner import clean_textbook_ocr
        from app.api.textbooks import (
            BatchChunkReview,
            BatchOcrCleanRequest,
            batch_clean_chunks,
            batch_review_chunks,
            list_textbook_chunks,
            review_summary,
        )
        from app.models.knowledge_source import KnowledgeChunk

        raw = "定 理 １．２：con-\ntinuous ﬁeld \uf022x \uf0ce R, x <= 0 => f(x) != 1\x1a\n\n\n\n"
        uni = clean_textbook_ocr(raw, mode='unicode')
        self.assertTrue(uni['changed'])
        self.assertIn('定理 1', uni['cleaned'])
        self.assertIn('continuous field', uni['cleaned'])
        self.assertIn('∀x ∈ R', uni['cleaned'])
        self.assertIn('≤ 0 ⇒', uni['cleaned'])
        self.assertNotIn('\x1a', uni['cleaned'])

        tex = clean_textbook_ocr(raw, mode='latex')
        self.assertIn(r'\forall', tex['cleaned'])
        self.assertIn(r'\le', tex['cleaned'])
        self.assertIn(r'\Rightarrow', tex['cleaned'])

        engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(engine)
        db = sessionmaker(bind=engine)()
        doc = KnowledgeDocument(title='复变函数', course='复变函数', review_status='draft')
        db.add(doc)
        db.flush()
        chunks = [
            KnowledgeChunk(document_id=doc.id, page_start=i, page_end=i, heading=f'§{i}',
                           content=(f'定 理 {i}：x <= {i}' if i != 3 else '   '), review_status='unreviewed')
            for i in range(1, 6)
        ]
        db.add_all(chunks)
        db.commit()

        # Page-range filter
        ranged = list_textbook_chunks(doc.id, status=None, q='', empty_only=False, page_from=2, page_to=4, offset=0, limit=20, db=db)
        self.assertEqual([x['page_start'] for x in ranged['items']], [2, 3, 4])

        # Dry-run batch OCR clean over range 1..4 (does not mutate DB)
        dry = batch_clean_chunks(doc.id, BatchOcrCleanRequest(page_from=1, page_to=4, mode='unicode', dry_run=True), db)
        self.assertEqual(dry['modified'], 3)  # pages 1, 2, 4 (page 3 empty)
        self.assertIn('定 理 1', db.get(KnowledgeChunk, chunks[0].id).content)

        # Apply batch OCR clean over range 1..4 (mutates DB & keeps reversible revisions without auto-approving)
        applied = batch_clean_chunks(doc.id, BatchOcrCleanRequest(page_from=1, page_to=4, mode='unicode', dry_run=False), db)
        self.assertEqual(applied['modified'], 3)
        self.assertIn('定理 1：x ≤ 1', db.get(KnowledgeChunk, chunks[0].id).content)
        self.assertEqual(db.get(KnowledgeChunk, chunks[0].id).review_status, 'unreviewed')
        self.assertEqual(len(chunk_revisions(chunks[0].id, db)['items']), 2)

        # Page-range batch approve 1..3 (skips empty page 3)
        approved = batch_review_chunks(doc.id, BatchChunkReview(page_from=1, page_to=3, review_status='approved', reason='第1-3页校对完成'), db)
        self.assertEqual(approved['updated'], 2)
        self.assertEqual(approved['skipped_empty_pages'], [3])

        summary = review_summary(doc.id, db)
        self.assertEqual(summary['approved'], 2)
        self.assertEqual(summary['page_min'], 1)
        self.assertEqual(summary['page_max'], 5)
        self.assertIsNotNone(summary['last_reviewed_page'])
        self.assertGreaterEqual(summary['today_revisions'], 2)
        self.assertTrue(len(summary['recent_activity']) >= 2)
        db.close()
