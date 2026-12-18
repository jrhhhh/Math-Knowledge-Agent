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


if __name__ == "__main__":
    unittest.main()
