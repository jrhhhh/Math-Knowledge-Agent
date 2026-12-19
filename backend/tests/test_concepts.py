import unittest

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.concepts import (
    RelationUpdateRequest,
    create_concept,
    delete_concept_relation,
    get_concept_relations,
    update_concept_relation,
)
from app.database import Base
from app.models.concept import Concept
from app.models.concept_relation import ConceptRelation


class ConceptCreationTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_same_name_and_field_reuses_existing_concept(self):
        first = create_concept("  紧致性冒烟测试 ", "用于测试", "拓扑学", self.db)
        second = create_concept("紧致性冒烟测试", "重复提交", "拓扑学", self.db)
        self.assertEqual(first.id, second.id)
        self.assertEqual(self.db.query(Concept).count(), 1)

    def test_relation_patch_reverse_and_delete(self):
        a = create_concept("开覆盖", "定义", "拓扑学", self.db)
        b = create_concept("紧集", "定义", "拓扑学", self.db)
        rel = ConceptRelation(source_concept_id=a.id, target_concept_id=b.id, relation="related", weight=0.6)
        self.db.add(rel)
        self.db.commit()

        info = get_concept_relations(b.id, self.db)
        self.assertEqual(info["related"][0]["relation_id"], rel.id)
        self.assertEqual(info["related"][0]["direction"], "in")

        updated = update_concept_relation(rel.id, RelationUpdateRequest(relation="prerequisite", reverse=True), self.db)
        self.assertEqual(updated["relation"], "prerequisite")
        self.assertEqual(updated["source_concept_id"], b.id)
        self.assertEqual(updated["target_concept_id"], a.id)

        with self.assertRaises(HTTPException) as bad:
            update_concept_relation(rel.id, RelationUpdateRequest(relation="bogus_type"), self.db)
        self.assertEqual(bad.exception.status_code, 422)

        self.assertEqual(delete_concept_relation(rel.id, self.db)["deleted"], rel.id)
        self.assertIsNone(self.db.get(ConceptRelation, rel.id))

    def test_fast_local_concept_ranking_and_short_circuit(self):
        from unittest.mock import patch
        from app.ai.concept_matcher import rank_local_concepts
        from app.api.ai import safe_semantic_retrieve_concepts
        from app.models.concept_alias import ConceptAlias

        c1 = create_concept("一致收敛", "函数列在区间上满足统一 epsilon-N 收敛条件", "数学分析", self.db)
        c2 = create_concept("拓扑同伦", "两个连续映射之间存在连续形变", "拓扑学", self.db)
        self.db.add(ConceptAlias(concept_id=c1.id, alias="uniform convergence"))
        self.db.commit()

        ranked = rank_local_concepts([c1, c2], self.db.query(ConceptAlias).all(), "为什么 uniform convergence 保持连续？")
        self.assertEqual(ranked[0]["concept"].id, c1.id)
        self.assertEqual(ranked[0]["similarity"], 0.98)

        with patch("app.api.ai.semantic_retrieve_concepts") as remote:
            hits = safe_semantic_retrieve_concepts(self.db, "请详细解释一致收敛为什么能保证极限函数的连续性？")
        remote.assert_not_called()
        self.assertEqual(hits[0]["concept"].id, c1.id)


if __name__ == "__main__":
    unittest.main()
