import unittest

from app.ai.formula_validator import validate_formula, repair_formula


class FormulaValidatorTests(unittest.TestCase):
    def test_balanced_formula(self):
        self.assertTrue(validate_formula(r"$f(x)=x^2$ \[x\]")["valid"])

    def test_unbalanced_formula_reports_reason(self):
        result = validate_formula(r"$f(x)={x^2$")
        self.assertFalse(result["valid"])
        self.assertTrue(result["issues"])

    def test_repairs_only_unambiguous_closing_delimiter(self):
        fixed, changes = repair_formula(r"结论：$x=1")
        self.assertEqual(fixed, r"结论：$x=1$")
        self.assertEqual(len(changes), 1)

    def test_detects_and_repairs_paren_and_bracket_delimiters(self):
        self.assertFalse(validate_formula(r"由 \(f(x)=x^2")["valid"])
        fixed_inline, inline_changes = repair_formula(r"由 \(f(x)=x^2")
        self.assertEqual(fixed_inline, r"由 \(f(x)=x^2\)")
        self.assertEqual(len(inline_changes), 1)

        self.assertFalse(validate_formula(r"\[x^2 + 1 = 0")["valid"])
        fixed_display, display_changes = repair_formula(r"\[x^2 + 1 = 0")
        self.assertEqual(fixed_display, r"\[x^2 + 1 = 0\]")
        self.assertEqual(len(display_changes), 1)


if __name__ == "__main__":
    unittest.main()
