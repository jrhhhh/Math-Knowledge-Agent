import base64
import json
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.ai.agent_controller import extract_proof_substep_checks, plan_hybrid_action
from app.ai.analyzer import VisionNotConfiguredError
from app.ai.counterexamples import search_counterexamples
from app.ai.symbolic_math import (
    symbolic_check_equivalence,
    symbolic_lagrange_kkt,
    symbolic_multivariate_analysis,
)


_TINY_PNG = "data:image/png;base64," + base64.b64encode(
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
).decode()


class P2CapabilitiesTests(unittest.TestCase):
    def test_multivariate_analysis_pd_and_saddle(self):
        pd = symbolic_multivariate_analysis("x^2 + y^2", variables=["x", "y"])
        self.assertEqual(pd["definiteness"], "positive_definite")
        self.assertTrue(pd["global_convex"])
        self.assertEqual(pd["stationary_points"], [{"x": "0", "y": "0"}])

        saddle = symbolic_multivariate_analysis("x^2 - y^2", variables=["x", "y"])
        self.assertEqual(saddle["definiteness"], "indefinite")
        self.assertFalse(saddle["global_convex"])

    def test_lagrange_kkt_equality_constraint(self):
        res = symbolic_lagrange_kkt("x^2 + y^2", ["x + y = 2"], variables=["x", "y"])
        self.assertTrue(res["all_verified"])
        self.assertTrue(any(s["point"] == {"x": "1", "y": "1"} and s["objective_value"] == "2" for s in res["solutions"]))

    def test_check_equivalence_and_witness(self):
        eq = symbolic_check_equivalence("sin(x)^2 + cos(x)^2", "1")
        self.assertTrue(eq["equivalent"])
        self.assertEqual(eq["status"], "computed")

        neq = symbolic_check_equivalence("(x+1)^2", "x^2 + 1")
        self.assertFalse(neq["equivalent"])
        self.assertEqual(neq["status"], "counterexample_found")
        self.assertIsNotNone(neq["witness"])

    def test_counterexample_catalog_and_hybrid_agent(self):
        hits = search_counterexamples("特征值相同的矩阵一定相似吗？")
        self.assertTrue(any(item["id"] == "same_eigenvalues_not_similar" for item in hits["items"]))

        substeps = extract_proof_substep_checks("证明矩阵 [[2,1],[1,2]] 是正定的")
        self.assertEqual(substeps[0]["operation"], "matrix_analysis")

        # Allowlisted LLM action accepted; disallowed action falls back safely
        ok_plan = plan_hybrid_action(
            "分析这个问题",
            llm_caller=lambda **_kw: json.dumps({"action": "counterexample_catalog", "reason": "查反例", "parameters": {"query": "相似"}}),
        )
        self.assertEqual(ok_plan["action"], "counterexample_catalog")
        self.assertEqual(ok_plan["planner_source"], "hybrid_llm")

        bad_plan = plan_hybrid_action(
            "分析这个问题",
            llm_caller=lambda **_kw: json.dumps({"action": "run_shell_command", "reason": "bad", "parameters": {}}),
        )
        self.assertEqual(bad_plan["planner_source"], "deterministic_fallback")

    def test_api_counterexamples_visual_ocr_and_claims_ledger(self):
        from app.database import SessionLocal
        from app.main import app
        from app.models.knowledge_source import KnowledgeChunk, KnowledgeDocument

        client = TestClient(app)
        cat = client.post("/ai/tools/counterexample-catalog", json={"query": "鞍点"})
        self.assertEqual(cat.status_code, 200)
        self.assertTrue(any(i["id"] == "saddle_point_gradient_zero" for i in cat.json()["items"]))

        # Seed a temporary document & chunk
        db = SessionLocal()
        try:
            doc = KnowledgeDocument(title="视觉测试书", course="最优化", chapter="第1章", source_uri="test://vis", review_status="draft")
            db.add(doc)
            db.flush()
            chunk = KnowledgeChunk(document_id=doc.id, page_start=1, page_end=1, heading="p1", content="原始文本", review_status="unreviewed")
            db.add(chunk)
            db.commit()
            doc_id = doc.id
        finally:
            db.close()

        # Invalid image rejected
        bad_img = client.post(f"/course-reader/books/{doc_id}/visual-assist", json={"page": 1, "image_data_url": "not-an-image", "mode": "ocr_latex"})
        self.assertEqual(bad_img.status_code, 422)

        # Missing vision model + empty local OCR (1x1 blank PNG) still returns 503 clearly
        with patch("app.api.course_reader.call_vision_model", side_effect=VisionNotConfiguredError("未配置视觉模型")):
            unconf = client.post(f"/course-reader/books/{doc_id}/visual-assist", json={"page": 1, "image_data_url": _TINY_PNG, "mode": "ocr_latex"})
        self.assertEqual(unconf.status_code, 503)

        # Zero-.env fallback: local OCR handles ocr_latex & bridges to DeepSeek for explain
        fake_ocr = {
            "empty": False,
            "latex": r"\[\int_0^\pi x \sin(x)\,dx = \pi\]",
            "plain_text": "int_0^pi x sin(x) dx = pi",
            "formula": r"\int_0^\pi x \sin(x)\,dx = \pi",
            "vision_text": "",
            "engine": "local_formula_ocr",
            "engines_used": ["rapid_latex_ocr"],
        }
        with patch("app.api.course_reader.call_vision_model", side_effect=VisionNotConfiguredError("no remote")), \
             patch("app.ai.local_vision.detect_ollama_vision_model", return_value=None), \
             patch("app.ai.local_vision.run_local_ocr_extract", return_value=fake_ocr):
            local_ocr = client.post(f"/course-reader/books/{doc_id}/visual-assist", json={"page": 1, "image_data_url": _TINY_PNG, "mode": "ocr_latex"})
        self.assertEqual(local_ocr.status_code, 200)
        self.assertEqual(local_ocr.json()["engine"], "local_formula_ocr")
        self.assertIn(r"\sin", local_ocr.json()["latex"])

        with patch("app.api.course_reader.call_vision_model", side_effect=VisionNotConfiguredError("no remote")), \
             patch("app.ai.local_vision.detect_ollama_vision_model", return_value=None), \
             patch("app.ai.local_vision.run_local_ocr_extract", return_value=fake_ocr), \
             patch("app.api.course_reader.call_deepseek", return_value="分部积分可得结果为 π。"):
            local_explain = client.post(f"/course-reader/books/{doc_id}/visual-assist", json={"page": 1, "image_data_url": _TINY_PNG, "mode": "explain", "question": "怎么计算？"})
        self.assertEqual(local_explain.status_code, 200)
        self.assertEqual(local_explain.json()["engine"], "local_formula_ocr_deepseek")
        self.assertIn("分部积分", local_explain.json()["answer"])

        # Mock vision OCR returns LaTeX and apply-ocr writes reversible revision
        with patch("app.api.course_reader.call_vision_model", return_value=r"\[\nabla f(x) = 0\]"):
            ocr = client.post(f"/course-reader/books/{doc_id}/visual-assist", json={"page": 1, "image_data_url": _TINY_PNG, "mode": "ocr_latex"})
        self.assertEqual(ocr.status_code, 200)
        self.assertIn(r"\nabla", ocr.json()["latex"])

        applied = client.post(f"/course-reader/books/{doc_id}/pages/1/apply-ocr", json={"content": r"\nabla f(x) = 0", "mode": "append"})
        self.assertEqual(applied.status_code, 200)

        # Proof analyze with persist_claims builds cascading claim chain
        fake_proof = json.dumps({
            "valid": True,
            "summary": "ok",
            "steps": [
                {"step": 1, "text": "前提：f 在闭区间连续", "status": "valid", "error_type": "none", "reason": "已知"},
                {"step": 2, "text": "结论：f 取得最大值", "status": "valid", "error_type": "none", "reason": "Weierstrass 定理"},
            ],
            "missing_assumptions": [],
            "suggestions": [],
        })
        with patch("app.api.ai.call_deepseek", return_value=fake_proof):
            pa = client.post("/ai/proof-analyze", json={
                "question": "证明闭区间连续函数有最大值",
                "proof": "1. f 连续\n2. 取得最大值",
                "persist_claims": True,
            })
        self.assertEqual(pa.status_code, 200)
        data = pa.json()
        self.assertEqual(len(data["claims"]), 2)
        c1, c2 = data["claims"][0]["id"], data["claims"][1]["id"]
        retracted = client.post(f"/ai/tasks/{data['request_id']}/claims/{c1}/retract", json={"reason": "区间未闭"})
        self.assertEqual(retracted.status_code, 200)
        self.assertEqual(retracted.json()["affected_ids"], [c1, c2])


if __name__ == "__main__":
    unittest.main()
