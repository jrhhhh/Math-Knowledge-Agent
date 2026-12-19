import unittest

from app.ai.exact_math import ExactMathError
from app.ai.symbolic_math import (
    dispatch_symbolic_math,
    format_symbolic_answer,
    solve_equation,
    solve_linear_system,
    solve_ode,
    symbolic_differentiate,
    symbolic_integrate,
    symbolic_limit,
    symbolic_matrix_analysis,
    symbolic_series,
)


class SymbolicMathTests(unittest.TestCase):
    def test_limit_two_sided_exists_and_disagreement(self):
        res = symbolic_limit("sin(x)/x", point="0")
        self.assertTrue(res["exists"])
        self.assertEqual(res["value"], "1")
        self.assertEqual(res["status"], "computed")

        inf_lim = symbolic_limit("(1 + 1/x)^x", point="oo")
        self.assertTrue(inf_lim["exists"])
        self.assertEqual(inf_lim["value"], "E")

        # 1/x at 0 must NOT silently return +oo; left = -oo, right = +oo -> does not exist!
        disagree = symbolic_limit("1/x", point="0")
        self.assertFalse(disagree["exists"])
        self.assertEqual(disagree["left_limit"], "-oo")
        self.assertEqual(disagree["right_limit"], "oo")
        self.assertIn("不存在", format_symbolic_answer(disagree))

    def test_symbolic_differentiate_and_higher_order(self):
        res = symbolic_differentiate("sin(x)*exp(x)", order=2)
        self.assertEqual(res["derivative"], "2*exp(x)*cos(x)")
        self.assertEqual(res["order"], 2)

    def test_indefinite_and_definite_integral_with_verification(self):
        indef = symbolic_integrate("x*exp(x)")
        self.assertTrue(indef["verified_by_differentiation"])
        self.assertIn("exp(x)", indef["antiderivative"])

        defin = symbolic_integrate("sin(x)", lower="0", upper="pi")
        self.assertEqual(defin["value"], "2")

        # Non-integrable expression returning unevaluated Integral must fail honestly
        with self.assertRaises(ExactMathError):
            symbolic_integrate("sin(x)/(log(x) + x^3)")

    def test_taylor_series_expansion(self):
        res = symbolic_series("sin(x)", point="0", order=5)
        self.assertIn("x**5/120", res["polynomial_part"])
        self.assertIn("O(x**6)", res["series"])

    def test_matrix_analysis_with_algebraic_self_checks(self):
        res = symbolic_matrix_analysis([[2, 1], [1, 2]])
        self.assertEqual(res["determinant"], "3")
        self.assertEqual(res["trace"], "4")
        self.assertEqual(res["rank"], 2)
        self.assertTrue(res["invertible"])
        self.assertTrue(res["checks"]["inverse_verified"])
        self.assertTrue(res["checks"]["trace_equals_eigen_sum"])
        self.assertTrue(res["checks"]["det_equals_eigen_product"])
        eigen_vals = {e["value"] for e in res["eigenvalues"]}
        self.assertEqual(eigen_vals, {"1", "3"})

    def test_linear_system_unique_infinite_and_inconsistent(self):
        uniq = solve_linear_system([[2, 1], [1, 3]], [5, 5])
        self.assertEqual(uniq["solution_type"], "unique")
        self.assertEqual(uniq["solution"], ["2", "1"])
        self.assertTrue(uniq["verified_substitution"])

        inf_sol = solve_linear_system([[1, 2], [2, 4]], [3, 6])
        self.assertEqual(inf_sol["solution_type"], "infinite")
        self.assertTrue(inf_sol["verified_substitution"])

        inconsistent = solve_linear_system([[1, 1], [1, 1]], [1, 2])
        self.assertEqual(inconsistent["solution_type"], "inconsistent")
        self.assertTrue(inconsistent["verified_substitution"])

    def test_ode_solver_with_checkodesol_verification(self):
        first = solve_ode("y' + 2*y = 0")
        self.assertTrue(first["verified_by_substitution"])
        self.assertTrue(any("exp(-2*x)" in s for s in first["solutions"]))

        second = solve_ode("y'' + y = 0")
        self.assertTrue(second["verified_by_substitution"])
        self.assertTrue(any("sin(x)" in s and "cos(x)" in s for s in second["solutions"]))

    def test_equation_solver_verifies_roots(self):
        res = solve_equation("x^3 - 6*x^2 + 11*x - 6 = 0")
        self.assertEqual(set(res["solutions"]), {"1", "2", "3"})
        self.assertTrue(res["all_roots_verified"])

    def test_rejects_unsafe_code_and_oversized_inputs(self):
        for bad in ("__import__('os').system('echo 1')", "eval('1+1')", "x**100", "open('/etc/passwd')"):
            with self.subTest(bad=bad), self.assertRaises(ExactMathError):
                symbolic_differentiate(bad)
        with self.assertRaises(ExactMathError):
            symbolic_matrix_analysis([[1] * 7 for _ in range(7)])
        with self.assertRaises(ExactMathError):
            dispatch_symbolic_math("unknown_op", {})


class SymbolicMathApiIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from app.main import app
        cls.client = TestClient(app)

    def test_symbolic_endpoint_and_capabilities(self):
        caps = self.client.get("/ai/tools/capabilities")
        self.assertEqual(caps.status_code, 200)
        self.assertTrue(caps.json()["bounded_sympy"]["available"])
        self.assertIn("solve_ode", caps.json()["bounded_sympy"]["operations"])

        r = self.client.post("/ai/tools/symbolic", json={"operation": "limit", "expression": "sin(x)/x", "point": "0"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["value"], "1")

        bad = self.client.post("/ai/tools/symbolic", json={"operation": "limit", "expression": "__import__('os')"})
        self.assertEqual(bad.status_code, 422)

    def test_agent_run_and_ask_use_bounded_sympy_without_model_calls(self):
        from unittest.mock import patch
        from uuid import uuid4

        cases = [
            ("求极限 sin(x)/x，x 趋于 0", "limit", "1"),
            ("求不定积分 x*exp(x)", "indefinite_integral", None),
            ("泰勒展开 sin(x) 到 5 阶", "series", None),
            ("求二阶导数 sin(x)*exp(x)", "symbolic_differentiate", None),
            ("求矩阵 [[2,1],[1,2]] 的特征值", "matrix_analysis", None),
            ("解线性方程组 [[2,1],[1,3]] * x = [5,5]", "solve_linear_system", None),
            ("解微分方程 y'' + y = 0", "solve_ode", None),
            ("解方程 x^3 - 6*x^2 + 11*x - 6 = 0", "solve_equation", None),
        ]
        with patch("app.api.ai.call_deepseek", side_effect=AssertionError("不应调用远端模型")):
            for question, expected_op, expected_val in cases:
                with self.subTest(question=question):
                    run_res = self.client.post("/ai/agent/run", json={"question": question, "request_id": f"sym-{uuid4().hex}"})
                    self.assertEqual(run_res.status_code, 200)
                    body = run_res.json()
                    self.assertEqual(body["status"], "completed_with_evidence")
                    self.assertEqual(body["trace"][0]["action"], "symbolic_math")
                    self.assertEqual(body["trace"][0]["result"]["operation"], expected_op)
                    if expected_val is not None:
                        self.assertEqual(body["trace"][0]["result"]["value"], expected_val)

            ask_res = self.client.post("/ai/ask", json={"question": "求极限 sin(x)/x，x 趋于 0", "agent_mode": True})
            self.assertEqual(ask_res.status_code, 200)
            ask_body = ask_res.json()
            self.assertEqual(ask_body["answer_source"], "symbolic_math_tool")
            self.assertEqual(ask_body["agent_tool_evidence"][0]["value"], "1")
            self.assertIn("= 1", ask_body["answer"])

    def test_symbolic_locked_deepseek_derivation_and_graceful_fallback(self):
        from unittest.mock import patch

        with patch("app.api.ai.call_deepseek", return_value="令 u=x, dv=e^x dx，由分部积分得 \\((x-1)e^x + C\\)。") as mock_llm:
            res = self.client.post("/ai/ask", json={"question": "求不定积分 x*exp(x)，请给出分部积分详细步骤", "agent_mode": True})
        self.assertEqual(res.status_code, 200)
        body = res.json()
        mock_llm.assert_called_once()
        # Verify the SymPy verified answer was injected into the locked prompt
        sent_prompt = mock_llm.call_args.kwargs["messages"][1]["content"]
        self.assertIn("已由受控 SymPy 符号引擎精确计算并核验的锁定结论", sent_prompt)
        self.assertEqual(body["answer_source"], "symbolic_math_guided")
        self.assertTrue(body["agent_tool_evidence"][0]["verified_by_differentiation"])

        # Explicit explain_with_model flag + fallback when LLM errors must still return verified SymPy answer
        with patch("app.api.ai.call_deepseek", side_effect=TimeoutError("timeout")):
            fb = self.client.post("/ai/ask", json={"question": "求极限 sin(x)/x，x 趋于 0", "agent_mode": True, "explain_with_model": True})
        self.assertEqual(fb.status_code, 200)
        fb_body = fb.json()
        self.assertEqual(fb_body["answer_source"], "symbolic_math_tool")
        self.assertIn("= 1", fb_body["answer"])
        self.assertIn("symbolic_guided_fallback", fb_body["degradation"])


if __name__ == "__main__":
    unittest.main()
