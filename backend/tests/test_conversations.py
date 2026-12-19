import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.conversations import (
    ConversationContextUpdate,
    ConversationCreate,
    ConversationUpdate,
    MessageCreate,
    ask_request,
    build_context_prompt,
    create_conversation,
    create_message,
    delete_conversation,
    extract_structured_memory,
    get_conversation,
    get_conversation_context,
    list_conversations,
    rebuild_conversation_summary,
    truncate_messages_after,
    update_conversation,
    update_conversation_context,
    _resolve_target_user_message,
)
from app.api.ai import retrieve_audited_sources, retrieve_study_notes
from app.models.knowledge_source import KnowledgeChunk, KnowledgeDocument
from app.models.study_note import StudyNote
from app.database import Base
from app.models.concept import Concept
from app.models.conversation import ConversationMessage


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_conversation_persists_messages_summary_and_concepts(self):
        concept = Concept(name="紧致性", type="concept", field="拓扑学")
        self.db.add(concept)
        self.db.commit()
        conversation = create_conversation(ConversationCreate(), self.db)
        result = {
            "answer": "连续映射下紧集的像仍然紧。",
            "answer_id": 5,
            "request_id": "abc123",
            "answer_source": "mock",
            "concepts": [{"id": concept.id, "similarity": 0.9}],
            "knowledge_graph": {"nodes": [], "edges": []},
            "knowledge_sources": [{"document_title": "拓扑学讲义", "content": "连续像保持紧性"}],
            "agent_tool_evidence": [{"status": "computed", "expression": "2 + 2", "value": 4}],
        }
        with patch("app.api.conversations._ask_impl", return_value=result) as asked:
            created = create_message(conversation["id"], MessageCreate(content="为什么连续映射保持紧致性？"), self.db)
        self.assertEqual(created["assistant_message"]["content"], result["answer"])
        self.assertEqual(asked.call_count, 1)
        prompt = asked.call_args.args[0].question
        self.assertIn("为什么连续映射保持紧致性？", prompt)
        restored = get_conversation(conversation["id"], self.db)
        self.assertEqual([message["role"] for message in restored["messages"]], ["user", "assistant"])
        self.assertEqual(restored["conversation"]["title"], "为什么连续映射保持紧致性？")
        metadata = restored["messages"][1]["metadata"]
        self.assertEqual(metadata["knowledge_sources"][0]["document_title"], "拓扑学讲义")
        self.assertEqual(metadata["agent_tool_evidence"][0]["value"], 4)
        self.assertEqual(self.db.execute(__import__("sqlalchemy").text("SELECT count(*) FROM message_concepts")).scalar(), 1)
        self.assertEqual(delete_conversation(conversation["id"], self.db)["deleted"], conversation["id"])
        self.assertEqual(self.db.execute(__import__("sqlalchemy").text("SELECT count(*) FROM message_concepts")).scalar(), 0)

    def test_list_update_and_delete_conversations(self):
        first = create_conversation(ConversationCreate(title="拓扑学"), self.db)
        second = create_conversation(ConversationCreate(title="分析学"), self.db)
        self.db.add_all([
            ConversationMessage(conversation_id=first["id"], role="user", content="紧致性"),
            ConversationMessage(conversation_id=second["id"], role="user", content="分析学"),
        ])
        self.db.commit()
        update_conversation(first["id"], ConversationUpdate(title="紧致性专题", topic="拓扑学"), self.db)
        listed = list_conversations(self.db)["items"]
        self.assertEqual({item["title"] for item in listed}, {"紧致性专题", "分析学"})
        self.assertEqual(get_conversation(first["id"], self.db)["conversation"]["topic"], "拓扑学")
        self.assertEqual(delete_conversation(second["id"], self.db)["deleted"], second["id"])
        self.assertEqual(len(list_conversations(self.db)["items"]), 1)

    def test_context_prompt_excludes_current_turn_and_forwards_deep_thinking(self):
        conversation = create_conversation(ConversationCreate(), self.db)
        with patch("app.api.conversations._ask_impl", return_value={"answer": "A1", "answer_id": 1}) as asked:
            create_message(conversation["id"], MessageCreate(content="问题1", deep_thinking=True), self.db)
            prompt = asked.call_args.args[0].question
            self.assertEqual(prompt.count("问题1"), 1)
            self.assertTrue(asked.call_args.args[0].deep_thinking)
        hint_req = ask_request(MessageCreate(content="问题2", teaching_mode="hint", deep_thinking=True), "p")
        self.assertFalse(hint_req.deep_thinking)

    def test_retry_and_edit_message_truncate_subsequent_turns(self):
        conversation = create_conversation(ConversationCreate(), self.db)
        with patch("app.api.conversations._ask_impl", return_value={"answer": "A1", "answer_id": 1}):
            t1 = create_message(conversation["id"], MessageCreate(content="原问题"), self.db)
        with patch("app.api.conversations._ask_impl", return_value={"answer": "A2", "answer_id": 2}):
            create_message(conversation["id"], MessageCreate(content="追问"), self.db)
        conv_obj = self.db.get(__import__("app.models.conversation", fromlist=["Conversation"]).Conversation, conversation["id"])
        user_id = t1["user_message"]["id"]

        reused, is_retry, is_edit = _resolve_target_user_message(
            conv_obj, MessageCreate(content="原问题", retry_user_message_id=user_id), "原问题", self.db
        )
        self.assertTrue(is_retry)
        self.assertFalse(is_edit)
        self.assertEqual(reused.id, user_id)
        remaining = get_conversation(conversation["id"], self.db)["messages"]
        self.assertEqual([m["id"] for m in remaining], [user_id])

        edited, is_retry2, is_edit2 = _resolve_target_user_message(
            conv_obj, MessageCreate(content="修改后的问题", edit_message_id=user_id), "修改后的问题", self.db
        )
        self.assertFalse(is_retry2)
        self.assertTrue(is_edit2)
        self.assertEqual(edited.content, "修改后的问题")
        self.assertEqual(get_conversation(conversation["id"], self.db)["conversation"]["title"], "修改后的问题")

    def test_structured_memory_context_pinning_and_dynamic_budget(self):
        concept = Concept(name="一致收敛", type="concept", field="数学分析")
        doc = KnowledgeDocument(title="实变草稿", course="分析", review_status="draft")
        note = StudyNote(title="一致收敛笔记", course="分析", content="一致收敛保持连续性。", archived=False)
        self.db.add_all([concept, doc, note])
        self.db.flush()
        chunk = KnowledgeChunk(document_id=doc.id, page_start=5, page_end=5, heading="一致收敛", content="若 fn 一致收敛于 f，且 fn 连续。", review_status="unreviewed")
        self.db.add(chunk)
        self.db.commit()

        conversation = create_conversation(ConversationCreate(), self.db)
        # Verify default strict approved-only vs opt-in unreviewed drafts + pinned chunk
        self.assertEqual(retrieve_audited_sources(self.db, "一致收敛", [{"concept": concept}], include_unreviewed=False), [])
        draft_hits = retrieve_audited_sources(self.db, "一致收敛", [{"concept": concept}], include_unreviewed=True)
        self.assertEqual(len(draft_hits), 1)
        self.assertEqual(draft_hits[0]["review_status"], "unreviewed")
        pinned_hits = retrieve_audited_sources(self.db, "任意问题", [], include_unreviewed=False, pinned_chunk_ids=[chunk.id])
        self.assertTrue(pinned_hits[0]["pinned"])
        note_hits = retrieve_study_notes(self.db, "无关词", [], pinned_note_ids=[note.id])
        self.assertEqual(note_hits[0]["id"], note.id)

        # Persist conversation pins & manual structured anchors
        updated = update_conversation_context(
            conversation["id"],
            ConversationContextUpdate(
                include_unreviewed_drafts=True,
                pinned_concept_ids=[concept.id],
                pinned_chunk_ids=[chunk.id],
                pinned_note_ids=[note.id],
                anchors={"definitions": ["设 K 为紧集"], "symbols": ["记 f: K → Y"], "lemmas": [], "open_questions": [], "rejected_paths": ["有限开集不等于紧"]},
            ),
            self.db,
        )
        self.assertTrue(updated["include_unreviewed_drafts"])
        self.assertEqual(updated["pinned_concepts"][0]["name"], "一致收敛")
        self.assertEqual(updated["pinned_chunks"][0]["id"], chunk.id)
        self.assertEqual(updated["pinned_notes"][0]["id"], note.id)

        conv_obj = self.db.get(__import__("app.models.conversation", fromlist=["Conversation"]).Conversation, conversation["id"])
        for i in range(12):
            self.db.add(ConversationMessage(conversation_id=conversation["id"], role="user" if i % 2 == 0 else "assistant", content=f"定义前提第{i}轮：记 x_{i} = {i}。因此第{i}步成立。"))
        self.db.commit()

        prompt = build_context_prompt(conv_obj, "下一步如何证明？", self.db)
        self.assertIn("设 K 为紧集", prompt)
        self.assertIn("第0轮", prompt)  # Dynamic budget retains >8 messages
        self.assertIn("第11轮", prompt)

        req = ask_request(MessageCreate(content="验证"), prompt, conv_obj)
        self.assertTrue(req.include_unreviewed_drafts)
        self.assertEqual(req.pinned_concept_ids, [concept.id])
        self.assertEqual(req.pinned_chunk_ids, [chunk.id])
        self.assertEqual(req.pinned_note_ids, [note.id])

        rebuilt = rebuild_conversation_summary(conversation["id"], self.db)
        self.assertTrue(rebuilt["context"]["anchors"]["definitions"])
        self.assertTrue(rebuilt["context"]["anchors"]["lemmas"])
        self.assertEqual(get_conversation_context(conversation["id"], self.db)["budget"]["message_count"], 12)

    def test_conversation_search_and_markdown_export(self):
        from app.api.conversations import export_conversation_markdown, list_conversations

        c1 = create_conversation(ConversationCreate(title="鲁歇定理讨论"), self.db)
        c2 = create_conversation(ConversationCreate(title="特征值验算"), self.db)
        with patch("app.api.conversations._ask_impl", return_value={
            "answer": r"结论：\(\lim_{x\to 0}\frac{\sin x}{x}=1\)。",
            "answer_id": 10,
            "answer_source": "symbolic_math_tool",
            "agent_tool_evidence": [{"status": "computed", "method": "bounded_sympy_limit"}],
        }):
            create_message(c1["id"], MessageCreate(content="解释鲁歇定理的条件"), self.db)
            create_message(c2["id"], MessageCreate(content="求矩阵特征值"), self.db)

        hits = list_conversations(q="鲁歇", db=self.db)["items"]
        self.assertEqual([x["id"] for x in hits], [c1["id"]])
        body_hits = list_conversations(q="sin x", db=self.db)["items"]
        self.assertEqual(len(body_hits), 2)

        exported = export_conversation_markdown(c1["id"], self.db)
        md = exported.body.decode("utf-8")
        self.assertIn("# 鲁歇定理讨论", md)
        self.assertIn(r"\(\lim_{x\to 0}\frac{\sin x}{x}=1\)", md)
        self.assertIn("SymPy 符号验算", md)
        self.assertIn("bounded_sympy_limit", md)


if __name__ == "__main__":
    unittest.main()
