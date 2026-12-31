import json
import shutil
import unittest
from subprocess import CompletedProcess
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.ai.lean_check import (
    LOCKED_LEAN_TEMPLATES,
    clear_lean_verify_cache,
    diagnose_lean_error_zh,
    generate_lean_skeleton,
    parse_axioms_output,
    parse_lean_diagnostics,
    resolve_lean_workspace,
    validate_lean_safety,
    validate_locked_signature,
    verify_locked_lean_proof,
)
from app.ai.lean_lsp import shutdown_all_lean_lsp
from app.ai.lean_review import (
    detect_proof_input_mode,
    detect_proof_shortcutting,
    draft_locked_signature,
    run_locked_lean_review,
)
from app.ai.lean_counterexample import probe_real_counterexamples


class LeanSafetyAndParserTests(unittest.TestCase):
    def test_safety_rejects_cheat_and_metaprogramming(self):
        for bad in (
            "sorry",
            "admit",
            "axiom foo : False",
            "#eval IO.println 1",
            "unsafe def x := 1",
            "open Lean",
            "by native_decide",
        ):
            with self.subTest(bad=bad):
                self.assertTrue(validate_lean_safety(bad))

    def test_validate_locked_signature(self):
        header, name = validate_locked_signature("theorem demo_t (n : Nat) : n = n")
        self.assertEqual(name, "demo_t")
        self.assertTrue(header.endswith(":= by"))
        with self.assertRaises(ValueError):
            validate_locked_signature("theorem bad (n : Nat) : n = n := rfl")
        with self.assertRaises(ValueError):
            validate_locked_signature("def not_theorem : Nat := 1")

    def test_parse_axioms_output(self):
        found, axioms, ok = parse_axioms_output("'t1' depends on axioms: [propext, Quot.sound]", "t1")
        self.assertTrue(found)
        self.assertTrue(ok)
        self.assertEqual(axioms, ["propext", "Quot.sound"])

        found2, axioms2, ok2 = parse_axioms_output("'t1' depends on axioms: [propext, sorryAx]", "t1")
        self.assertTrue(found2)
        self.assertFalse(ok2)
        self.assertIn("sorryAx", axioms2)

        found3, axioms3, ok3 = parse_axioms_output("'t1' does not depend on any axioms", "t1")
        self.assertTrue(found3)
        self.assertTrue(ok3)
        self.assertEqual(axioms3, [])

    def test_parse_diagnostics_maps_multiline_goals_to_step(self):
        markers = [
            {"step": 1, "label": "step_1", "line_start": 2, "line_end": 2, "tactic_snippet": "have step_1 := by"},
            {"step": 2, "label": "step_2", "line_start": 3, "line_end": 4, "tactic_snippet": "omega"},
        ]
        raw = (
            "/tmp/Check.lean:3:2: error: unsolved goals\n"
            "  n : Nat\n"
            "  ⊢ n + 1 = n\n"
        )
        parsed = parse_lean_diagnostics(raw, markers, header_line_count=1)
        self.assertEqual(parsed["first_failed_step"], 2)
        self.assertEqual(len(parsed["unsolved_goals"]), 1)
        self.assertEqual(parsed["steps"][0]["status"], "passed")
        self.assertEqual(parsed["steps"][1]["status"], "failed")

    def test_detect_input_mode(self):
        self.assertEqual(detect_proof_input_mode("intro h\nhave hq := h hp\nexact hq"), "lean")
        self.assertEqual(detect_proof_input_mode("因为任意偶数可以写成 2k，所以两个偶数之和也是 2(k+m)。"), "natural_language")


class LeanLockedReviewPipelineTests(unittest.TestCase):
    def test_natural_language_mode_returns_formal_draft_verified_and_repairs_once(self):
        responses = [
            json.dumps({
                "steps": [{"step": 1, "original_text": "应用前提", "lean_label": "step_1", "lean_code": "intro h hnq hp\nexact bad_name"}],
                "final_tactic": "",
                "faithfulness_warnings": ["需确认前提顺序"],
            }),
            json.dumps({
                "steps": [{"step": 1, "original_text": "应用前提", "lean_label": "step_1", "lean_code": "intro h hnq hp\nexact hnq (h hp)"}],
                "final_tactic": "",
                "faithfulness_warnings": [],
            }),
        ]
        calls = {"n": 0}

        def fake_llm(**_kwargs):
            val = responses[calls["n"]]
            calls["n"] += 1
            return val

        def fake_verify(*_args, **_kwargs):
            if calls["n"] == 1:
                return {"status": "formal_check_failed", "axioms_ok": False, "axioms": [], "steps": [], "raw_output": "unknown identifier 'bad_name'"}
            return {"status": "formally_verified", "axioms_ok": True, "axioms": [], "steps": [{"step": 1, "label": "step_1", "status": "passed", "diagnostics": []}]}

        with patch("app.ai.lean_review.verify_locked_lean_proof", side_effect=fake_verify):
            res = run_locked_lean_review(
                question="证明逆否命题",
                formal_statement=LOCKED_LEAN_TEMPLATES["contrapositive_imp"]["formal_statement"],
                proof_text="假设 P 推出 Q，且 ¬Q 成立。如果 P 成立，则推出 Q，与 ¬Q 矛盾。",
                theorem_name="contrapositive_imp",
                mode="natural_language",
                llm_caller=fake_llm,
                max_repair_rounds=2,
            )
        self.assertEqual(res["review_status"], "formal_draft_verified")
        self.assertFalse(res["auto_confirm_eligible"])
        self.assertEqual(res["repair_rounds_used"], 1)

    @unittest.skipUnless(shutil.which("lean"), "Lean 4 not installed on this runner")
    def test_real_lean_locked_proof_pass_and_goals_remaining(self):
        tmpl = LOCKED_LEAN_TEMPLATES["contrapositive_imp"]
        ok = verify_locked_lean_proof(
            tmpl["formal_statement"],
            tmpl["reference_proof_body"],
            theorem_name=tmpl["theorem_name"],
        )
        self.assertEqual(ok["status"], "formally_verified")
        self.assertTrue(ok["axioms_ok"])

        incomplete = verify_locked_lean_proof(
            "theorem incomplete_demo (n : Nat) : n + 1 = n := by",
            "have step_1 : n + 0 = n := by omega\nomega",
            theorem_name="incomplete_demo",
        )
        self.assertEqual(incomplete["status"], "formal_goals_remaining")
        self.assertIsNotNone(incomplete["first_failed_step"])


class LeanApiIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.main import app
        cls.client = TestClient(app)

    def test_templates_and_problem_lock_and_attempt_review(self):
        tmpls = self.client.get("/ai/tools/lean-templates")
        self.assertEqual(tmpls.status_code, 200)
        self.assertGreaterEqual(tmpls.json()["total"], 8)

        created = self.client.post("/problems/", json={
            "title": "Lean 锁定测试题",
            "content": "证明 P → Q 推出 ¬Q → ¬P",
            "difficulty": "基础",
        })
        self.assertEqual(created.status_code, 200)
        pid = created.json()["id"]

        tmpl = LOCKED_LEAN_TEMPLATES["contrapositive_imp"]
        locked = self.client.put(f"/problems/{pid}/formal-statement", json={
            "formal_statement": tmpl["formal_statement"],
            "formal_imports": "",
            "locked": True,
        })
        self.assertEqual(locked.status_code, 200)
        self.assertEqual(locked.json()["formal_status"], "locked")

        attempt = self.client.post(f"/problems/{pid}/attempts", json={
            "answer": tmpl["reference_proof_body"],
            "independent": True,
        })
        self.assertEqual(attempt.status_code, 200)
        aid = attempt.json()["id"]

        fake_review = {
            "status": "formally_verified",
            "review_status": "formally_verified",
            "input_mode": "lean",
            "axioms_ok": True,
            "axioms": [],
            "steps": [],
            "summary_zh": "ok",
        }
        with patch("app.ai.lean_review.run_locked_lean_review", return_value=fake_review):
            resp = self.client.post(f"/problems/attempts/{aid}/lean-review", json={
                "mode": "lean",
                "auto_confirm_direct_lean": True,
            })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["correctness"], "correct")
        self.assertEqual(resp.json()["lean_review"]["review_status"], "formally_verified")

        # Natural language formal_draft_verified must NEVER auto-mark correctness!
        attempt2 = self.client.post(f"/problems/{pid}/attempts", json={"answer": "自然语言证明"})
        aid2 = attempt2.json()["id"]
        fake_draft = {**fake_review, "input_mode": "natural_language", "review_status": "formal_draft_verified", "auto_confirm_eligible": False}
        with patch("app.ai.lean_review.run_locked_lean_review", return_value=fake_draft):
            resp2 = self.client.post(f"/problems/attempts/{aid2}/lean-review", json={
                "mode": "natural_language",
                "auto_confirm_direct_lean": True,
            })
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.json()["correctness"], "unverified")

    def test_lean_draft_signature_and_skeleton_endpoints(self):
        skel = self.client.post("/ai/tools/lean-skeleton", json={
            "formal_statement": "theorem sk_demo (P Q : Prop) : (P → Q) ↔ (¬ Q → ¬ P) := by",
        })
        self.assertEqual(skel.status_code, 200)
        self.assertIn("constructor", skel.json()["skeleton"])
        self.assertIn("intro", skel.json()["skeleton"])

        fake_draft = json.dumps({
            "formal_statement": "theorem my_imp (A B : Prop) : A → B → A := by",
            "theorem_name": "my_imp",
            "backtranslation_zh": "若 A 和 B 成立，则 A 成立。",
            "assumptions_notes": [],
        })
        with patch("app.api.ai.call_deepseek", return_value=fake_draft):
            draft = self.client.post("/ai/tools/lean-draft-signature", json={"question": "证明若 A 和 B 成立则 A 成立"})
        self.assertEqual(draft.status_code, 200)
        self.assertEqual(draft.json()["theorem_name"], "my_imp")
        self.assertIn("草案", draft.json()["warning"])


class LeanV2DiagnosticsAndProbeTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        shutdown_all_lean_lsp()

    def tearDown(self):
        clear_lean_verify_cache()

    def test_diagnose_lean_error_zh_patterns(self):
        omega_msg = "omega could not prove the goal:\na possible counterexample may satisfy the constraints\n  a ≥ 0"
        d1 = diagnose_lean_error_zh(omega_msg)
        self.assertEqual(d1["category"], "arithmetic_counterexample")
        self.assertIsNotNone(d1["counterexample"])

        goal_msg = "unsolved goals\nx : Nat\n⊢ x + 0 = x"
        d2 = diagnose_lean_error_zh(goal_msg)
        self.assertEqual(d2["category"], "unsolved_goal")
        self.assertEqual(d2["goal_state"]["target"], "x + 0 = x")
        self.assertTrue(any(h["name"] == "x" for h in d2["goal_state"]["hypotheses"]))

        tm_msg = "type mismatch\n  h\nhas type\n  Nat\nbut is expected to have type\n  Int"
        d3 = diagnose_lean_error_zh(tm_msg)
        self.assertEqual(d3["category"], "type_mismatch")

        ml_msg = "unknown tactic 'linarith'"
        d4 = diagnose_lean_error_zh(ml_msg, imports="")
        self.assertEqual(d4["category"], "missing_mathlib_tactic")

    def test_generate_lean_skeleton(self):
        s_imp = generate_lean_skeleton("theorem t_imp (P Q : Prop) : P → Q := by")
        self.assertIn("intro h", s_imp["skeleton"])
        s_and = generate_lean_skeleton("theorem t_and (P Q : Prop) : P ∧ Q := by")
        self.assertIn("have step_1", s_and["skeleton"])
        s_iff = generate_lean_skeleton("theorem t_iff (P Q : Prop) : P ↔ Q := by")
        self.assertIn("constructor", s_iff["skeleton"])

    def test_draft_locked_signature_repairs_once_and_never_auto_locks(self):
        responses = [
            json.dumps({"formal_statement": "def bad := 1", "theorem_name": "bad", "backtranslation_zh": "坏"}),
            json.dumps({"formal_statement": "theorem ok_sig (n : Nat) : n = n := by", "theorem_name": "ok_sig", "backtranslation_zh": "自然数等于自身"}),
        ]
        idx = {"i": 0}

        def fake_llm(**_kwargs):
            val = responses[idx["i"]]
            idx["i"] += 1
            return val

        res = draft_locked_signature(question="自然数等于自身", llm_caller=fake_llm, max_repair_rounds=1)
        self.assertEqual(res["theorem_name"], "ok_sig")
        self.assertEqual(res["repair_rounds_used"], 1)
        self.assertIn("草案", res["warning"])

    def test_verify_cache_respects_unavailable_lean(self):
        clear_lean_verify_cache()
        tmpl = LOCKED_LEAN_TEMPLATES["conjunction_comm_chain"]
        if shutil.which("lean"):
            first = verify_locked_lean_proof(tmpl["formal_statement"], tmpl["reference_proof_body"], theorem_name=tmpl["theorem_name"])
            self.assertEqual(first["status"], "formally_verified")
            second = verify_locked_lean_proof(tmpl["formal_statement"], tmpl["reference_proof_body"], theorem_name=tmpl["theorem_name"])
            self.assertTrue(second.get("cache_hit"))
        with patch("app.ai.lean_check.shutil.which", return_value=None):
            unavailable = verify_locked_lean_proof(tmpl["formal_statement"], tmpl["reference_proof_body"], theorem_name=tmpl["theorem_name"])
        self.assertEqual(unavailable["status"], "unavailable")

    def test_resolve_lean_workspace_env_disable_and_autodiscover(self):
        import os
        with patch.dict(os.environ, {"MATH_AGENT_LEAN_PROJECT": "none"}, clear=False):
            ws, auto = resolve_lean_workspace()
            self.assertIsNone(ws)
            self.assertFalse(auto)

    @unittest.skipUnless(shutil.which("lean"), "Lean 4 not installed on this runner")
    def test_all_14_init_templates_compile_cleanly(self):
        init_templates = {k: v for k, v in LOCKED_LEAN_TEMPLATES.items() if not v.get("requires_mathlib")}
        self.assertGreaterEqual(len(init_templates), 14)
        for tid, tmpl in init_templates.items():
            with self.subTest(template=tid):
                res = verify_locked_lean_proof(
                    tmpl["formal_statement"],
                    tmpl["reference_proof_body"],
                    theorem_name=tmpl["theorem_name"],
                    imports=tmpl["imports"],
                )
                self.assertEqual(res["status"], "formally_verified", msg=res.get("details"))
                self.assertTrue(res["axioms_ok"])

    @unittest.skipUnless(
        bool(shutil.which("lake") and resolve_lean_workspace()[0] is not None),
        "Mathlib 4 workspace not installed on this runner",
    )
    def test_all_24_mathlib_templates_compile_cleanly(self):
        ml_templates = {k: v for k, v in LOCKED_LEAN_TEMPLATES.items() if v.get("requires_mathlib")}
        self.assertGreaterEqual(len(ml_templates), 24)
        for tid, tmpl in ml_templates.items():
            with self.subTest(template=tid):
                res = verify_locked_lean_proof(
                    tmpl["formal_statement"],
                    tmpl["reference_proof_body"],
                    theorem_name=tmpl["theorem_name"],
                    imports=tmpl["imports"],
                )
                self.assertEqual(res["status"], "formally_verified", msg=res.get("details"))
                self.assertTrue(res["axioms_ok"])

    def test_extended_security_blocks_metaprogramming(self):
        for bad in (
            "macro \"x\" : term => `(1)",
            "elab \"y\" : tactic => pure ()",
            "syntax \"z\" : term",
            "set_option maxHeartbeats 0",
            "attribute [simp] foo",
            "exact sorryAx _ false",
        ):
            with self.subTest(bad=bad):
                self.assertTrue(validate_lean_safety(bad))

    def test_real_counterexample_probe_and_anti_shortcutting(self):
        ce = probe_real_counterexamples(
            {"hypotheses": [{"name": "h", "type": "0 ≤ a"}], "target": "a ^ 2 ≥ a"},
            question="实数不等式",
        )
        self.assertTrue(ce["real_counterexamples"])
        self.assertEqual(ce["real_counterexamples"][0]["assignment"]["a"], 0.5)

        ce2 = probe_real_counterexamples(None, question="鞍点")
        self.assertTrue(ce2["related_counterexamples"])

        flagged, reason = detect_proof_shortcutting(
            "第一步展开括号。\n第二步利用平方非负。\n第三步移项得到结论。\n第四步证毕。",
            "nlinarith",
            [],
        )
        self.assertTrue(flagged)
        self.assertIsNotNone(reason)

        not_flagged, _ = detect_proof_shortcutting(
            "第一步配方。\n第二步平方非负。\n第三步移项。",
            "have h1 : 0 ≤ (a - b) ^ 2 := by positivity\nnlinarith",
            [],
        )
        self.assertFalse(not_flagged)


class LeanL3ApiAndLspTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.main import app
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        shutdown_all_lean_lsp()

    def test_mathlib_search_and_problem_bank_endpoints(self):
        from app.ai.mathlib_index import mathlib_index_stats
        if mathlib_index_stats().get("ready"):
            res = self.client.get("/ai/tools/mathlib-search?q=紧集&limit=5")
            self.assertEqual(res.status_code, 200)
            body = res.json()
            self.assertIn("Mathlib.Topology.Compactness.Compact", body["recommended_imports"])
            self.assertTrue(any("Compact" in it["name"] or "compact" in it["name"] for it in body["items"]))

        imp = self.client.post("/problems/from-lean-template", json={"template_id": "topology_compact_image"})
        self.assertEqual(imp.status_code, 200)
        self.assertEqual(imp.json()["formal_status"], "locked")

        dup = self.client.post("/problems/from-lean-template", json={"template_id": "topology_compact_image"})
        self.assertEqual(dup.status_code, 200)
        self.assertTrue(dup.json()["already_exists"])

        raw_prob = self.client.post("/problems/", json={
            "title": "紧集连续像测试",
            "content": "证明紧集在连续映射下的像仍为紧集",
            "difficulty": "应用",
        })
        pid = raw_prob.json()["id"]
        cand = self.client.post("/problems/formalize-candidates", json={"problem_ids": [pid], "use_llm": False})
        self.assertEqual(cand.status_code, 200)
        self.assertFalse(cand.json()["auto_locked"])
        item = cand.json()["items"][0]
        self.assertEqual(item["source"], "template_match")
        self.assertEqual(item["template_id"], "topology_compact_image")

        all_probs = self.client.get("/problems/").json()
        target = next(p for p in all_probs if p["id"] == pid)
        self.assertEqual(target["formal_status"], "none")

    @unittest.skipUnless(
        bool(shutil.which("lake") and resolve_lean_workspace()[0] is not None),
        "Mathlib 4 workspace not installed on this runner",
    )
    def test_lsp_warm_goal_and_hover_and_verify(self):
        tmpl = LOCKED_LEAN_TEMPLATES["real_am_gm_two"]
        clear_lean_verify_cache()
        goal_res = self.client.post("/ai/tools/lean-goal", json={
            "formal_statement": tmpl["formal_statement"],
            "proof": "have h : 0 ≤ (a - b) ^ 2 := by positivity\nnlinarith",
            "line": 2,
            "column": 0,
            "formal_imports": tmpl["imports"],
        })
        self.assertEqual(goal_res.status_code, 200)
        gbody = goal_res.json()
        self.assertEqual(gbody["status"], "ok")
        self.assertIsNotNone(gbody["primary_goal"])
        self.assertIn("2 * a * b", gbody["primary_goal"]["target"])

        r2 = verify_locked_lean_proof(
            tmpl["formal_statement"],
            "have h : 0 ≤ (a - b) ^ 2 := by positivity\nhave h2 : 0 ≤ (a - b) ^ 2 := h\nnlinarith",
            theorem_name=tmpl["theorem_name"],
            imports=tmpl["imports"],
        )
        self.assertEqual(r2["status"], "formally_verified")
        self.assertEqual(r2["engine"], "lean_lsp")
        self.assertTrue(r2["lsp_warm"])

        hov_res = self.client.post("/ai/tools/lean-hover", json={
            "formal_statement": tmpl["formal_statement"],
            "proof": "have h : 0 ≤ (a - b) ^ 2 := by positivity\nnlinarith",
            "line": 1,
            "column": 33,
            "formal_imports": tmpl["imports"],
        })
        self.assertEqual(hov_res.status_code, 200)
        self.assertTrue(hov_res.json()["contents"])

    @unittest.skipUnless(shutil.which("lean"), "Lean 4 not installed on this runner")
    def test_lsp_init_only_goal_and_hover_for_ci(self):
        tmpl = LOCKED_LEAN_TEMPLATES["contrapositive_imp"]
        g_res = self.client.post("/ai/tools/lean-goal", json={
            "formal_statement": tmpl["formal_statement"],
            "proof": "intro h hnq hp\nexact hnq (h hp)",
            "line": 2,
            "column": 0,
        })
        self.assertEqual(g_res.status_code, 200)
        self.assertEqual(g_res.json()["status"], "ok")
        self.assertEqual(g_res.json()["primary_goal"]["target"], "False")

    def test_l4_socratic_hints_analytics_and_today_dashboard(self):
        stmt = LOCKED_LEAN_TEMPLATES["contrapositive_imp"]["formal_statement"]
        h1 = self.client.post("/ai/tools/lean-hint", json={"formal_statement": stmt, "proof": "", "level": 1})
        self.assertEqual(h1.status_code, 200)
        self.assertEqual(h1.json()["suggested_tactics"], [])
        self.assertIsNone(h1.json()["code_patch"])

        h2 = self.client.post("/ai/tools/lean-hint", json={"formal_statement": stmt, "proof": "", "level": 2})
        self.assertEqual(h2.status_code, 200)
        self.assertTrue(h2.json()["suggested_tactics"])
        self.assertIsNone(h2.json()["code_patch"])

        h3 = self.client.post("/ai/tools/lean-hint", json={"formal_statement": stmt, "proof": "", "level": 3})
        self.assertEqual(h3.status_code, 200)
        self.assertTrue(h3.json()["code_patch"])
        self.assertEqual(h3.json()["records_hint_level"], 3)

        p = self.client.post("/problems/", json={"title": "L4 画像题", "content": "证明 x ≤ 7", "difficulty": "基础"}).json()
        self.client.put(f"/problems/{p['id']}/formal-statement", json={
            "formal_statement": LOCKED_LEAN_TEMPLATES["linear_ineq_bound"]["formal_statement"],
            "locked": True,
        })
        att = self.client.post(f"/problems/{p['id']}/attempts", json={"answer": "omega"}).json()
        fake_fail = {
            "status": "formal_goals_remaining",
            "review_status": "formal_goals_remaining",
            "input_mode": "lean",
            "axioms_ok": False,
            "diagnoses_zh": [{"category": "arithmetic_counterexample", "summary_zh": "缺前提"}],
        }
        with patch("app.ai.lean_review.run_locked_lean_review", return_value=fake_fail):
            self.client.post(f"/problems/attempts/{att['id']}/lean-review", json={"mode": "lean"})

        analytics = self.client.get("/learning/lean-analytics")
        self.assertEqual(analytics.status_code, 200)
        self.assertGreaterEqual(analytics.json()["lean_reviewed_attempts"], 1)
        self.assertIsNotNone(analytics.json()["top_weakness"])

        nxt = self.client.get(f"/problems/next?problem_id={p['id']}")
        self.assertEqual(nxt.status_code, 200)
        self.assertIsNotNone(nxt.json().get("lean_focus"))

        dash = self.client.get("/learning/today-dashboard")
        self.assertEqual(dash.status_code, 200)
        dbody = dash.json()
        self.assertIn("summary_counts", dbody)
        self.assertIn("lean_analytics", dbody)
        self.assertIn("unfinished_work", dbody)

    @unittest.skipUnless(shutil.which("lean"), "Lean 4 not installed on this runner")
    def test_real_lean_step_isolation_and_goal_state_and_omega_counterexample(self):
        res = verify_locked_lean_proof(
            "theorem iso_test (x y : Int) (h1 : x ≤ 2 * y + 1) (h2 : y ≤ 3) : x ≤ 7 := by",
            (
                "have step_1 : 2 * y ≤ 6 := by omega\n"
                "have step_2 : x ≤ 0 := by omega\n"
                "have step_3 : 2 * y + 1 ≤ 7 := by omega\n"
                "omega"
            ),
            theorem_name="iso_test",
        )
        self.assertEqual(res["status"], "formal_goals_remaining")
        self.assertEqual(res["first_failed_step"], 2)
        self.assertTrue(res["step_isolation_ran"])
        self.assertIsNotNone(res["goal_before_failure"])
        self.assertEqual(res["goal_before_failure"]["target"], "x ≤ 7")
        self.assertGreaterEqual(len(res["omega_counterexamples"]), 1)
        by_step = {s["step"]: s["status"] for s in res["steps"]}
        self.assertEqual(by_step[1], "passed")
        self.assertEqual(by_step[2], "failed")
        self.assertEqual(by_step[3], "isolated_passed")


if __name__ == "__main__":
    unittest.main()
