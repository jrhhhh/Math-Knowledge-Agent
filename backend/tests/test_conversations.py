import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.conversations import (
    ConversationCreate,
    ConversationUpdate,
    MessageCreate,
    ask_request,
    build_context_prompt,
    create_conversation,
    create_message,
    delete_conversation,
    get_conversation,
    list_conversations,
    truncate_messages_after,
    update_conversation,
    _resolve_target_user_message,
)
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


if __name__ == "__main__":
    unittest.main()
