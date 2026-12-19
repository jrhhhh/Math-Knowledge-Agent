import json
import threading
import unittest
from unittest.mock import patch
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.database import Base
from app.models.knowledge_source import KnowledgeDocument, KnowledgeChunk
from app.models.chunk_revision import ChunkRevision
from app.models.course_reading import CourseMessage, CourseExerciseDraft
from app.models.study_note import StudyNote
from app.api.course_reader import (ReadingScope, ReadingQuestion, StateUpdate, resolve_scope, new_conversation, get_state, update_state, get_conversation, generate_reply, save_note, approve_draft, DraftReview, build_messages, supersede_answer)
from app.api.textbooks import edit_chunk
from fastapi import HTTPException

class CourseReaderTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite:///:memory:')
        Base.metadata.create_all(self.engine)
        self.db=sessionmaker(bind=self.engine)()
        self.a=KnowledgeDocument(title='教材 A',course='数学分析',review_status='draft')
        self.b=KnowledgeDocument(title='教材 B',course='线性代数',review_status='draft')
        self.db.add_all([self.a,self.b]);self.db.flush()
        self.chunks=[]
        for book in [self.a,self.b]:
            for p,text in [(1,'连续函数在紧集上的像仍然紧。'),(2,'直接证明从已知条件开始，逐步得到结论。'),(3,'')]:
                chunk=KnowledgeChunk(document_id=book.id,page_start=p,page_end=p,content=text,review_status='unreviewed');self.db.add(chunk);self.chunks.append(chunk)
        self.db.commit()
        self.chat=new_conversation(self.a.id,self.db)['id']
    def tearDown(self):
        self.db.close();self.engine.dispose()
    def test_scope_limits_foreign_chunks_and_selection(self):
        base=ReadingScope(start=1,end=1)
        self.assertEqual(resolve_scope(self.a.id,base,self.db)['sources'][0]['review_status'],'unreviewed')
        for scope in [ReadingScope(start=1,end=4),ReadingScope(start=2,end=1),ReadingScope(start=1,end=2),ReadingScope(start=1,end=1,chunk_ids=[self.chunks[3].id]),ReadingScope(start=3,end=3),ReadingScope(start=1,end=1,mode='selection',selection='伪造的教材文字')]:
            with self.assertRaises(HTTPException):resolve_scope(self.a.id,scope,self.db)
        selected=resolve_scope(self.a.id,ReadingScope(start=1,end=1,mode='selection',selection='连续 函数'),self.db)
        self.assertEqual(selected['selection'],'连续 函数')
    def test_state_is_book_bound_and_validated(self):
        update_state(self.a.id,StateUpdate(page=2,zoom=1.25,bookmarks=[2,2],panel_ratio=.6,conversation_id=self.chat),self.db)
        self.assertEqual(get_state(self.a.id,self.db)['bookmarks'],[2])
        self.assertEqual(get_state(self.b.id,self.db)['page'],1)
        for payload in [StateUpdate(page=4),StateUpdate(bookmarks=[-1]),StateUpdate(conversation_id=self.chat)]:
            with self.assertRaises(HTTPException):update_state(self.b.id,payload,self.db)
        with self.assertRaises(HTTPException):get_conversation(self.b.id,self.chat,self.db)
    def generate(self,action='explain'):
        payload=ReadingQuestion(question='解释这个结论',action=action,scope=ReadingScope(start=1,end=1))
        snapshot=resolve_scope(self.a.id,payload.scope,self.db)
        tokens=[]
        value=json.dumps({'title':'连续函数','content':'证明像集紧。','solution':'拉回开覆盖。'},ensure_ascii=False) if action=='quiz' else '教材依据 [PDF p1]：连续函数在紧集上的像仍然紧。补充解释：需要连续性。'
        with patch('app.api.course_reader.call_deepseek',return_value=value):
            result=generate_reply(self.a.id,self.chat,payload,snapshot,threading.Event(),lambda k,d:tokens.append((k,d)),self.db)
        return result,snapshot
    def test_snapshot_and_note_survive_source_changes(self):
        result,snapshot=self.generate()
        before=result['assistant']['context']['source_hash']
        edit_chunk(self.chunks[0].id,{'content':'修改后的教材内容','review_status':'unreviewed'},self.db)
        history=get_conversation(self.a.id,self.chat,self.db)['items']
        self.assertEqual(history[-1]['context']['source_hash'],before)
        self.assertIn('连续函数',history[-1]['context']['sources'][0]['content'])
        note=save_note(self.a.id,result['assistant']['id'],self.db)
        origin=json.loads(self.db.get(StudyNote,note['id']).origin_json)
        self.assertEqual(origin['reading_context']['source_hash'],before)
        self.assertEqual(save_note(self.a.id,result['assistant']['id'],self.db)['id'],note['id'])
        with self.assertRaises(HTTPException):save_note(self.b.id,result['assistant']['id'],self.db)
    def test_selection_exposes_only_selected_material(self):
        payload=ReadingQuestion(question='这是什么意思',scope=ReadingScope(mode='selection',start=2,end=2,selection='从已知条件开始'))
        snapshot=resolve_scope(self.a.id,payload.scope,self.db)
        prompt=build_messages(self.chat,payload,snapshot,self.db)[-1]['content']
        self.assertIn('从已知条件开始',prompt)
        self.assertNotIn('逐步得到结论',prompt)
    def test_cancel_does_not_save_assistant(self):
        cancel=threading.Event();cancel.set()
        payload=ReadingQuestion(question='解释',scope=ReadingScope(start=1,end=1))
        snapshot=resolve_scope(self.a.id,payload.scope,self.db)
        with patch('app.api.course_reader.call_deepseek',return_value='不能入库的回答') as provider:
            with self.assertRaises(Exception):generate_reply(self.a.id,self.chat,payload,snapshot,cancel,lambda *args:None,self.db)
        provider.assert_not_called()
        self.assertEqual(self.db.query(CourseMessage).filter_by(role='assistant').count(),0)
        self.assertEqual(self.db.query(CourseMessage).first().status,'cancelled')
    def test_quiz_stays_draft_until_explicit_review_and_is_idempotent(self):
        result,snapshot=self.generate('quiz');draft=self.db.get(CourseExerciseDraft,result['draft_id'])
        self.assertEqual(draft.status,'draft');self.assertIsNone(draft.problem_id)
        with self.assertRaises(HTTPException):approve_draft(self.a.id,draft.id,DraftReview(title=draft.title,content=draft.content,solution=draft.solution),self.db)
        payload=DraftReview(title='经核对的题目',content=draft.content,solution=draft.solution,confirmed=True)
        approved=approve_draft(self.a.id,draft.id,payload,self.db)
        self.assertEqual(approve_draft(self.a.id,draft.id,payload,self.db)['problem_id'],approved['problem_id'])
        with self.assertRaises(HTTPException):approve_draft(self.b.id,draft.id,payload,self.db)

    def test_quiz_restores_escaped_newlines_without_changing_tex(self):
        payload=ReadingQuestion(question='练习',action='quiz',scope=ReadingScope(start=1,end=1))
        snapshot=resolve_scope(self.a.id,payload.scope,self.db)
        fields={'title':'真值表','content':'判断命题','solution':r'第一行\n第二行：\(\neg A\) 和 \(\nabla f\)'}
        with patch('app.api.course_reader.call_deepseek',return_value=json.dumps(fields)):
            result=generate_reply(self.a.id,self.chat,payload,snapshot,threading.Event(),lambda *args:None,self.db)
        solution=self.db.get(CourseExerciseDraft,result['draft_id']).solution
        self.assertIn('第一行\n第二行',solution)
        self.assertIn(r'\neg A',solution)
        self.assertIn(r'\nabla f',solution)

    def test_graph_book_bound_snapshot_cache_and_candidate(self):
        from app.api.course_reader import generate_reading_graph
        from app.api.ai import get_graph_candidate
        result,snapshot=self.generate()
        graph={'nodes':[{'id':'a','name':'连续函数','type':'concept'},{'id':'b','name':'紧集','type':'concept'}], 'edges':[{'source':'a','target':'b','relation':'related'}]}
        with patch('app.api.ai.call_deepseek',return_value=json.dumps(graph,ensure_ascii=False)) as model:
            generated=generate_reading_graph(self.a.id,self.chat,self.db)
            self.assertEqual(generate_reading_graph(self.a.id,self.chat,self.db)['candidate_id'],generated['candidate_id'])
            self.assertEqual(model.call_count,1)
        saved=get_graph_candidate(generated['candidate_id'],self.db)
        self.assertEqual(saved['status'],'pending')
        self.assertIsNone(saved['conversation_id'])
        self.assertEqual(saved['source_message_ids'],[])
        self.assertTrue(saved['evidence'])
        for item in saved['evidence']:
            self.assertIsNone(item['source_message_id'])
            self.assertEqual(item['context']['reading_context']['source_hash'],snapshot['source_hash'])
            self.assertEqual(item['context']['reading_context']['document_id'],self.a.id)
        edit_chunk(self.chunks[0].id,{'content':'改动原文','review_status':'unreviewed'},self.db)
        self.assertEqual(get_graph_candidate(saved['id'],self.db)['evidence'],saved['evidence'])
        with self.assertRaises(HTTPException):generate_reading_graph(self.b.id,self.chat,self.db)

    def test_graph_requires_completed_answer(self):
        from app.api.course_reader import generate_reading_graph
        with patch('app.api.ai.call_deepseek') as model:
            with self.assertRaises(HTTPException):generate_reading_graph(self.a.id,self.chat,self.db)
            self.db.add(CourseMessage(conversation_id=self.chat,role='assistant',content='失败',status='failed',context_json='{}',request_id='failed'))
            self.db.commit()
            with self.assertRaises(HTTPException):generate_reading_graph(self.a.id,self.chat,self.db)
            model.assert_not_called()

    def test_corrected_answer_is_kept_in_history_but_excluded_from_prompts_and_graph(self):
        from app.api.course_reader import generate_reading_graph
        first, _ = self.generate()
        wrong = self.db.get(CourseMessage, first['assistant']['id'])
        wrong.content = '旧错误：紧集的像一定不紧。'
        self.db.commit()
        supersede_answer(self.a.id, self.chat, wrong.id, self.db)
        self.assertEqual(get_conversation(self.a.id, self.chat, self.db)['items'][-1]['status'], 'superseded')
        prompt = build_messages(self.chat, ReadingQuestion(question='重新解释', scope=ReadingScope(start=1, end=1)), resolve_scope(self.a.id, ReadingScope(start=1, end=1), self.db), self.db)
        self.assertNotIn('旧错误', str(prompt))
        self.generate()
        graph = {'nodes':[{'id':'a','name':'连续函数','type':'concept'}, {'id':'b','name':'紧集','type':'concept'}], 'edges':[]}
        with patch('app.api.ai.call_deepseek', return_value=json.dumps(graph, ensure_ascii=False)) as model:
            generate_reading_graph(self.a.id, self.chat, self.db)
        self.assertNotIn('旧错误', model.call_args.kwargs['messages'][-1]['content'])

    def test_textbook_candidate_needs_page_verified_evidence_before_save(self):
        from app.api.course_reader import generate_reading_graph
        from app.api.ai import review_textbook_evidence, TextbookEvidenceReview, validate_graph_candidate, save_graph_candidate, textbook_evidence_subjects, update_graph_candidate, GraphCandidateUpdateRequest
        from app.models.graph_candidate import GraphCandidate
        self.generate()
        graph = {'nodes':[{'id':'a','name':'连续函数','type':'concept'}, {'id':'b','name':'紧集','type':'concept'}], 'edges':[{'source':'a','target':'b','relation':'supports'}]}
        with patch('app.api.ai.call_deepseek', return_value=json.dumps(graph, ensure_ascii=False)):
            generated = generate_reading_graph(self.a.id, self.chat, self.db)
        candidate_id = generated['candidate_id']
        with patch('app.api.ai.validate_graph_semantics', return_value={'valid':True,'confidence':.95,'issues':[],'invalid_edges':[]}):
            validate_graph_candidate(candidate_id, self.db)
        with self.assertRaises(HTTPException) as error:
            save_graph_candidate(candidate_id, self.db)
        self.assertEqual(error.exception.status_code, 409)
        subjects = textbook_evidence_subjects(json.loads(self.db.get(GraphCandidate, candidate_id).graph_json))
        subject_type, subject_key = next(iter(subjects))
        with self.assertRaises(HTTPException) as error:
            review_textbook_evidence(candidate_id, TextbookEvidenceReview(subject_type=subject_type, subject_key=subject_key, page=1, excerpt='     '), self.db)
        self.assertEqual(error.exception.status_code, 422)
        with self.assertRaises(HTTPException):
            review_textbook_evidence(candidate_id, TextbookEvidenceReview(subject_type=subject_type, subject_key=subject_key, page=2, excerpt='连续函数在紧集上的像仍然紧。'), self.db)
        for subject_type, subject_key in subjects:
            review_textbook_evidence(candidate_id, TextbookEvidenceReview(subject_type=subject_type, subject_key=subject_key, page=1, excerpt='连续函数在紧集上的像仍然紧。'), self.db)
        revised = json.loads(self.db.get(GraphCandidate, candidate_id).graph_json)
        revised['edges'] = []
        update_graph_candidate(candidate_id, GraphCandidateUpdateRequest(graph=revised), self.db)
        current = json.loads(self.db.get(GraphCandidate, candidate_id).graph_json)
        self.assertEqual(len(current['edges']), 0)
        from app.models.graph_evidence import GraphEvidence
        self.assertEqual(sum(item.source_kind == 'textbook_verified' for item in self.db.query(GraphEvidence).filter_by(candidate_id=candidate_id)), 2)
        with patch('app.api.ai.validate_graph_semantics', return_value={'valid':True,'confidence':.95,'issues':[],'invalid_edges':[]}):
            validate_graph_candidate(candidate_id, self.db)
        self.assertEqual(save_graph_candidate(candidate_id, self.db)['status'], 'saved')

    def test_cross_page_search_isolates_book_and_filters_status(self):
        from app.api.course_reader import search_book_chunks
        edit_chunk(self.chunks[0].id, {'content': '连续函数在紧集上的像仍然紧。', 'review_status': 'approved'}, self.db)
        res_all = search_book_chunks(self.a.id, q='连续 紧集', status=None, limit=20, db=self.db)
        self.assertEqual(res_all['total'], 1)
        self.assertEqual(res_all['items'][0]['page_start'], 1)
        res_approved = search_book_chunks(self.a.id, q='直接证明', status='approved', limit=20, db=self.db)
        self.assertEqual(res_approved['total'], 0)
        res_unrev = search_book_chunks(self.a.id, q='直接证明', status='unreviewed', limit=20, db=self.db)
        self.assertEqual(res_unrev['total'], 1)
        self.assertEqual(res_unrev['items'][0]['page_start'], 2)

    def test_deep_thinking_meta_and_retry_edit_preserve_approved_drafts(self):
        payload = ReadingQuestion(question='解释第一页', action='explain', scope=ReadingScope(start=1, end=1), deep_thinking=True)
        snapshot = resolve_scope(self.a.id, payload.scope, self.db)
        def fake_model(**kwargs):
            if kwargs.get('on_reasoning'):
                kwargs['on_reasoning']('先检查连续性与紧集定义。')
            return '教材依据 [PDF p1]：连续像保紧。'
        with patch('app.api.course_reader.call_deepseek', side_effect=fake_model):
            first = generate_reply(self.a.id, self.chat, payload, snapshot, threading.Event(), lambda *a: None, self.db)
        assistant_msg = first['assistant']
        self.assertTrue(assistant_msg['meta']['deep_thinking'])
        self.assertIn('连续性', assistant_msg['meta']['reasoning_content'])
        self.assertEqual(assistant_msg['context']['source_hash'], snapshot['source_hash'])

        user_id = self.db.query(CourseMessage).filter_by(conversation_id=self.chat, role='user').order_by(CourseMessage.id.asc()).first().id
        # Retry reuses the same user message and truncates old assistant reply without duplicating turns
        retry_payload = ReadingQuestion(question='解释第一页', action='explain', scope=ReadingScope(start=1, end=1), retry_user_message_id=user_id)
        with patch('app.api.course_reader.call_deepseek', return_value='重写后的解释 [PDF p1]'):
            generate_reply(self.a.id, self.chat, retry_payload, snapshot, threading.Event(), lambda *a: None, self.db)
        msgs = get_conversation(self.a.id, self.chat, self.db)['items']
        self.assertEqual([m['role'] for m in msgs], ['user', 'assistant'])
        self.assertEqual(msgs[0]['id'], user_id)
        self.assertIn('重写后的解释', msgs[1]['content'])

        # Edit updates content in place
        edit_payload = ReadingQuestion(question='请给出反例思路', action='explain', scope=ReadingScope(start=1, end=1), edit_message_id=user_id)
        with patch('app.api.course_reader.call_deepseek', return_value='编辑后的回答 [PDF p1]'):
            generate_reply(self.a.id, self.chat, edit_payload, snapshot, threading.Event(), lambda *a: None, self.db)
        msgs2 = get_conversation(self.a.id, self.chat, self.db)['items']
        self.assertEqual(msgs2[0]['content'], '请给出反例思路')
        self.assertEqual(len(msgs2), 2)

        # Approved exercise draft blocks destructive overwrite
        quiz_res, _ = self.generate('quiz')
        draft = self.db.get(CourseExerciseDraft, quiz_res['draft_id'])
        approve_draft(self.a.id, draft.id, DraftReview(title=draft.title, content=draft.content, solution=draft.solution, confirmed=True), self.db)
        with self.assertRaises(HTTPException) as ctx:
            generate_reply(self.a.id, self.chat, retry_payload, snapshot, threading.Event(), lambda *a: None, self.db)
        self.assertEqual(ctx.exception.status_code, 409)

    def test_extra_chunk_ids_basket_and_selection_page_context(self):
        extra_chunk = KnowledgeChunk(document_id=self.a.id, page_start=2, page_end=2, heading='定理2', content='定理：有界闭集是紧集。', review_status='unreviewed')
        self.db.add(extra_chunk)
        self.db.commit()
        p1_chunk = self.db.query(KnowledgeChunk).filter_by(document_id=self.a.id, page_start=1).first()
        # Cross-book pin rejected
        other_chunk = self.db.query(KnowledgeChunk).filter_by(document_id=self.b.id).first()
        with self.assertRaises(HTTPException) as bad:
            resolve_scope(self.a.id, ReadingScope(mode='page', start=1, end=1, extra_chunk_ids=[other_chunk.id]), self.db)
        self.assertEqual(bad.exception.status_code, 422)

        # Selection mode with extra pinned page + page context hint
        selected = p1_chunk.content[:6]
        scope = ReadingScope(mode='selection', start=1, end=1, selection=selected, extra_chunk_ids=[extra_chunk.id], include_page_context=True)
        snapshot = resolve_scope(self.a.id, scope, self.db)
        self.assertEqual(len(snapshot['extra_sources']), 1)
        self.assertEqual(snapshot['extra_sources'][0]['chunk_id'], extra_chunk.id)
        msgs = build_messages(self.chat, ReadingQuestion(question='联系定理2解释', scope=scope), snapshot, self.db)
        self.assertIn('有界闭集是紧集', msgs[-1]['content'])
        self.assertIn('用户钉选的跨页参考', msgs[-1]['content'])

    def test_quiz_parses_tagged_latex_repaired_json_and_retries_once(self):
        from app.api.course_reader import parse_quiz_payload

        tagged = (
            "<<<TITLE>>>\n紧集与连续映射\n"
            "<<<CONTENT>>>\n设 \\(\\{x \\mid 0 \\le x \\le 1\\}\\)，证明 \\(f\\) 连续时像集紧。\n"
            "<<<SOLUTION>>>\n待核对：利用开覆盖 \\(\\bigcup_i U_i\\) 拉回，且 \\(\\nabla g\\) 与 \\(\\neg A\\) 保持原样。\n"
            "<<<END>>>"
        )
        parsed = parse_quiz_payload(tagged)
        self.assertEqual(parsed['title'], '紧集与连续映射')
        self.assertIn(r'\{x \mid 0 \le x \le 1\}', parsed['content'])
        self.assertIn(r'\nabla g', parsed['solution'])

        broken_json = (
            '```json\n'
            '{"title":"集合练习","content":"设 \\{x \\mid 0 \\le x \\le 1\\}\x1a",\n'
            '"solution":"待核对：因为 \\(x \\le 1\\)，\n所以成立。"}\n'
            '```'
        )
        repaired = parse_quiz_payload(broken_json)
        self.assertEqual(repaired['title'], '集合练习')
        self.assertNotIn('\x1a', repaired['content'])
        self.assertIn(r'\mid', repaired['content'])

        payload = ReadingQuestion(question='生成练习', action='quiz', scope=ReadingScope(start=1, end=1))
        snapshot = resolve_scope(self.a.id, payload.scope, self.db)
        with patch('app.api.course_reader.call_deepseek', side_effect=['无标记纯文本响应', tagged]) as mocked:
            result = generate_reply(self.a.id, self.chat, payload, snapshot, threading.Event(), lambda *a: None, self.db)
        self.assertEqual(mocked.call_count, 2)
        self.assertIsNotNone(result['draft_id'])
        draft = self.db.get(CourseExerciseDraft, result['draft_id'])
        self.assertEqual(draft.title, '紧集与连续映射')
