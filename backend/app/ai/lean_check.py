from __future__ import annotations

import copy
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any


LEAN_THEOREMS = {
    "nat_add_zero": "example (n : Nat) : n + 0 = n := by simp",
    "nat_zero_add": "example (n : Nat) : 0 + n = n := by simp",
}

ALLOWED_STANDARD_AXIOMS = frozenset({"propext", "Classical.choice", "Quot.sound"})
ALLOWED_IMPORT_PREFIXES = ("Init", "Std", "Mathlib")
MAX_LEAN_PROOF_LENGTH = 16000

_FORBIDDEN_LEAN_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bsorry\b", "禁止使用占位证明 sorry"),
    (r"\bsorryAx\b", "禁止引用 sorryAx 公理"),
    (r"\badmit\b", "禁止使用占位证明 admit"),
    (r"\baxiom\b", "禁止声明自定义 axiom"),
    (r"\bopaque\b", "禁止声明 opaque 常量"),
    (r"\bnative_decide\b", "禁止使用 native_decide（绕过内核公理审计）"),
    (r"#eval\b", "禁止使用 #eval 执行代码"),
    (r"#exec\b", "禁止使用 #exec 执行代码"),
    (r"\bunsafe\b", "禁止使用 unsafe 关键字"),
    (r"\bimplemented_by\b", "禁止使用 implemented_by"),
    (r"\bextern\b", "禁止使用 extern 外部调用"),
    (r"\bmacro\b", "禁止定义自定义 macro"),
    (r"\bmacro_rules\b", "禁止定义 macro_rules"),
    (r"\belab\b", "禁止定义自定义 elab 扩展"),
    (r"\belab_rules\b", "禁止定义 elab_rules"),
    (r"\bsyntax\b", "禁止定义自定义 syntax"),
    (r"\bdeclare_syntax_cat\b", "禁止声明 declare_syntax_cat"),
    (r"\bset_option\b", "禁止使用 set_option 修改编译器选项"),
    (r"\battribute\s*\[", "禁止使用 attribute 修改声明属性"),
    (r"\bIO\b", "禁止引用 IO 模块"),
    (r"\bSystem\b", "禁止引用 System 模块"),
    (r"\bopen\s+Lean\b", "禁止打开 Lean 元编程命名空间"),
    (r"\bimport\s+Lean\b", "禁止导入 Lean 元编程模块"),
)

_FORBIDDEN_SIGNATURE_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bsorry\b", "签名头禁止包含 sorry"),
    (r"\bsorryAx\b", "签名头禁止包含 sorryAx"),
    (r"\badmit\b", "签名头禁止包含 admit"),
    (r"\baxiom\b", "签名头禁止包含 axiom"),
    (r"#eval\b", "签名头禁止包含 #eval"),
    (r"#exec\b", "签名头禁止包含 #exec"),
    (r"\bmacro\b", "签名头禁止包含 macro"),
    (r"\belab\b", "签名头禁止包含 elab"),
    (r"\bsyntax\b", "签名头禁止包含 syntax"),
    (r"\bset_option\b", "签名头禁止包含 set_option"),
    (r"\battribute\s*\[", "签名头禁止包含 attribute"),
    (r"\bIO\b", "签名头禁止包含 IO"),
    (r"\bSystem\b", "签名头禁止包含 System"),
    (r"\bunsafe\b", "签名头禁止包含 unsafe"),
    (r"\bopen\s+Lean\b", "签名头禁止包含 open Lean"),
)

LOCKED_LEAN_TEMPLATES: dict[str, dict[str, Any]] = {
    "contrapositive_imp": {
        "id": "contrapositive_imp",
        "title": "逆否命题等价蕴含",
        "category": "逻辑与证明方法",
        "difficulty": "基础",
        "statement_zh": "对于任意命题 P、Q，若 P → Q，则 ¬Q → ¬P。",
        "theorem_name": "contrapositive_imp",
        "imports": "",
        "formal_statement": "theorem contrapositive_imp (P Q : Prop) : (P → Q) → (¬ Q → ¬ P) := by",
        "reference_proof_body": (
            "intro h hnq hp\n"
            "have hq : Q := h hp\n"
            "exact hnq hq"
        ),
    },
    "nat_add_comm_step": {
        "id": "nat_add_comm_step",
        "title": "自然数加法结合与交换",
        "category": "代数基础",
        "difficulty": "基础",
        "statement_zh": "对任意自然数 a、b、c，有 a + (b + c) = b + (a + c)。",
        "theorem_name": "nat_add_comm_step",
        "imports": "",
        "formal_statement": "theorem nat_add_comm_step (a b c : Nat) : a + (b + c) = b + (a + c) := by",
        "reference_proof_body": (
            "have h1 : a + (b + c) = (a + b) + c := (Nat.add_assoc a b c).symm\n"
            "have h2 : a + b = b + a := Nat.add_comm a b\n"
            "omega"
        ),
    },
    "even_plus_even": {
        "id": "even_plus_even",
        "title": "偶数之和仍为偶数",
        "category": "数论与整除",
        "difficulty": "基础",
        "statement_zh": "若自然数 a、b 均为偶数，则 a + b 也是偶数。",
        "theorem_name": "even_plus_even",
        "imports": "",
        "formal_statement": "theorem even_plus_even (a b : Nat) (ha : ∃ k, a = 2 * k) (hb : ∃ m, b = 2 * m) : ∃ n, a + b = 2 * n := by",
        "reference_proof_body": (
            "rcases ha with ⟨k, hk⟩\n"
            "rcases hb with ⟨m, hm⟩\n"
            "have hsum : a + b = 2 * (k + m) := by omega\n"
            "exact ⟨k + m, hsum⟩"
        ),
    },
    "linear_ineq_bound": {
        "id": "linear_ineq_bound",
        "title": "线性不等式上界放缩",
        "category": "不等式",
        "difficulty": "基础",
        "statement_zh": "若整数 x、y 满足 x ≤ 2y + 1 且 y ≤ 3，则 x ≤ 7。",
        "theorem_name": "linear_ineq_bound",
        "imports": "",
        "formal_statement": "theorem linear_ineq_bound (x y : Int) (h1 : x ≤ 2 * y + 1) (h2 : y ≤ 3) : x ≤ 7 := by",
        "reference_proof_body": (
            "have h3 : 2 * y ≤ 6 := by omega\n"
            "have h4 : 2 * y + 1 ≤ 7 := by omega\n"
            "omega"
        ),
    },
    "divisibility_trans": {
        "id": "divisibility_trans",
        "title": "整除关系的传递性",
        "category": "数论与整除",
        "difficulty": "应用",
        "statement_zh": "对自然数 a、b、c，若 a ∣ b 且 b ∣ c，则 a ∣ c。",
        "theorem_name": "divisibility_trans",
        "imports": "",
        "formal_statement": "theorem divisibility_trans (a b c : Nat) (hab : a ∣ b) (hbc : b ∣ c) : a ∣ c := by",
        "reference_proof_body": (
            "rcases hab with ⟨k, hk⟩\n"
            "rcases hbc with ⟨m, hm⟩\n"
            "have hmul : c = a * (k * m) := by\n"
            "  rw [hm, hk, Nat.mul_assoc]\n"
            "exact ⟨k * m, hmul⟩"
        ),
    },
    "nat_sum_step": {
        "id": "nat_sum_step",
        "title": "等差数列求和归纳步",
        "category": "数学归纳法",
        "difficulty": "应用",
        "statement_zh": "已知归纳假设 2s = n(n + 1)，证明 2(s + (n + 1)) = (n + 1)(n + 2)。",
        "theorem_name": "nat_sum_step",
        "imports": "",
        "formal_statement": "theorem nat_sum_step (n s : Nat) (ih : 2 * s = n * (n + 1)) : 2 * (s + (n + 1)) = (n + 1) * (n + 2) := by",
        "reference_proof_body": (
            "have h1 : 2 * (s + (n + 1)) = 2 * s + 2 * (n + 1) := by omega\n"
            "have h2 : (n + 1) * (n + 2) = n * (n + 1) + 2 * (n + 1) := by\n"
            "  rw [show n + 2 = n + 2 from rfl, Nat.mul_add, Nat.mul_comm (n + 1) n, Nat.mul_comm (n + 1) 2]\n"
            "omega"
        ),
    },
    "int_linear_triangle": {
        "id": "int_linear_triangle",
        "title": "绝对值界约束双边不等式",
        "category": "不等式",
        "difficulty": "基础",
        "statement_zh": "若整数 x、y 满足 -x ≤ y、x ≤ y 且 y ≤ 4，则 x ≤ 4 且 -4 ≤ x。",
        "theorem_name": "int_linear_triangle",
        "imports": "",
        "formal_statement": "theorem int_linear_triangle (x y : Int) (hx : -x ≤ y) (hxy : x ≤ y) (hz : y ≤ 4) : x ≤ 4 ∧ -4 ≤ x := by",
        "reference_proof_body": (
            "have h1 : x ≤ 4 := by omega\n"
            "have h2 : -4 ≤ x := by omega\n"
            "exact ⟨h1, h2⟩"
        ),
    },
    "conjunction_comm_chain": {
        "id": "conjunction_comm_chain",
        "title": "合取拆解与蕴含链",
        "category": "逻辑与证明方法",
        "difficulty": "基础",
        "statement_zh": "已知 P ∧ Q 且 Q → R，推出 R ∧ P。",
        "theorem_name": "conjunction_comm_chain",
        "imports": "",
        "formal_statement": "theorem conjunction_comm_chain (P Q R : Prop) : (P ∧ Q) ∧ (Q → R) → R ∧ P := by",
        "reference_proof_body": (
            "intro h\n"
            "have hp : P := h.1.1\n"
            "have hq : Q := h.1.2\n"
            "have hr : R := h.2 hq\n"
            "exact ⟨hr, hp⟩"
        ),
    },
    "direct_proof_chain": {
        "id": "direct_proof_chain",
        "title": "直接法三段论蕴含链",
        "category": "逻辑与证明方法",
        "difficulty": "基础",
        "statement_zh": "已知 A → B 且 B → C，用直接法证明 A → C。",
        "theorem_name": "direct_proof_chain",
        "imports": "",
        "formal_statement": "theorem direct_proof_chain (A B C : Prop) : (A → B) → (B → C) → (A → C) := by",
        "reference_proof_body": (
            "intro hab hbc ha\n"
            "have hb : B := hab ha\n"
            "exact hbc hb"
        ),
    },
    "contradiction_equiv": {
        "id": "contradiction_equiv",
        "title": "反证法推导蕴含结构",
        "category": "逻辑与证明方法",
        "difficulty": "基础",
        "statement_zh": "若同时假设 A 与 ¬B 可推出矛盾（False），则 A → B 成立。",
        "theorem_name": "contradiction_equiv",
        "imports": "",
        "formal_statement": "theorem contradiction_equiv (A B : Prop) : (A ∧ ¬ B → False) → (A → B) := by",
        "reference_proof_body": (
            "intro h ha\n"
            "apply Classical.byContradiction\n"
            "intro hnb\n"
            "exact h ⟨ha, hnb⟩"
        ),
    },
    "contrapositive_iff": {
        "id": "contrapositive_iff",
        "title": "原命题与逆否命题双向等价",
        "category": "逻辑与证明方法",
        "difficulty": "应用",
        "statement_zh": "证明命题 (P → Q) 与其逆否命题 (¬Q → ¬P) 双向等价。",
        "theorem_name": "contrapositive_iff",
        "imports": "",
        "formal_statement": "theorem contrapositive_iff (P Q : Prop) : (P → Q) ↔ (¬ Q → ¬ P) := by",
        "reference_proof_body": (
            "constructor\n"
            "· intro h hnq hp\n"
            "  exact hnq (h hp)\n"
            "· intro h hp\n"
            "  apply Classical.byContradiction\n"
            "  intro hnq\n"
            "  exact h hnq hp"
        ),
    },
    "continuous_comp_open": {
        "id": "continuous_comp_open",
        "title": "连续映射的复合仍连续（开集原像）",
        "category": "拓扑与分析",
        "difficulty": "应用",
        "statement_zh": "若 f : X → Y 与 g : Y → Z 均满足开集原像为开集，证明复合映射 g ∘ f 仍连续。",
        "theorem_name": "continuous_comp_open",
        "imports": "",
        "formal_statement": (
            "theorem continuous_comp_open {X Y Z : Type} "
            "(OpenX : (X → Prop) → Prop) (OpenY : (Y → Prop) → Prop) (OpenZ : (Z → Prop) → Prop) "
            "(f : X → Y) (g : Y → Z) "
            "(hf : ∀ V, OpenY V → OpenX (fun x => V (f x))) "
            "(hg : ∀ W, OpenZ W → OpenY (fun y => W (g y))) : "
            "∀ W, OpenZ W → OpenX (fun x => W (g (f x))) := by"
        ),
        "reference_proof_body": (
            "intro W hW\n"
            "have h1 : OpenY (fun y => W (g y)) := hg W hW\n"
            "exact hf (fun y => W (g y)) h1"
        ),
    },
    "even_square": {
        "id": "even_square",
        "title": "偶数的平方仍为偶数",
        "category": "数论与整除",
        "difficulty": "应用",
        "statement_zh": "若自然数 n 是偶数（存在 k 使 n = 2k），则 n² 也是偶数。",
        "theorem_name": "even_square",
        "imports": "",
        "formal_statement": "theorem even_square (n : Nat) (h : ∃ k, n = 2 * k) : ∃ m, n * n = 2 * m := by",
        "reference_proof_body": (
            "rcases h with ⟨k, hk⟩\n"
            "have hsq : n * n = 2 * (2 * k * k) := by\n"
            "  rw [hk]\n"
            "  have hmul : (2 * k) * (2 * k) = 2 * (2 * k * k) := by\n"
            "    rw [Nat.mul_assoc, Nat.mul_left_comm k 2 k, ← Nat.mul_assoc 2 k k]\n"
            "  exact hmul\n"
            "exact ⟨2 * k * k, hsq⟩"
        ),
    },
    "nat_pow2_gt_n": {
        "id": "nat_pow2_gt_n",
        "title": "数学归纳法证明 n < 2ⁿ",
        "category": "数学归纳法",
        "difficulty": "进阶",
        "statement_zh": "对所有自然数 n，用完整数学归纳法证明 n < 2ⁿ。",
        "theorem_name": "nat_pow2_gt_n",
        "imports": "",
        "formal_statement": "theorem nat_pow2_gt_n : ∀ n : Nat, n < 2 ^ n := by",
        "reference_proof_body": (
            "intro n\n"
            "induction n with\n"
            "| zero =>\n"
            "  simp\n"
            "| succ k ih =>\n"
            "  have hpow : 2 ^ (k + 1) = 2 ^ k + 2 ^ k := by\n"
            "    rw [Nat.pow_succ, Nat.mul_two]\n"
            "  have hpos : 1 ≤ 2 ^ k := Nat.one_le_two_pow\n"
            "  omega"
        ),
    },
    "real_am_gm_two": {
        "id": "real_am_gm_two",
        "title": "实数二元 AM-GM 不等式",
        "category": "实数分析",
        "difficulty": "基础",
        "requires_mathlib": True,
        "statement_zh": "对任意实数 a、b，证明 2ab ≤ a² + b²。",
        "theorem_name": "real_am_gm_two",
        "imports": "import Mathlib.Data.Real.Basic\nimport Mathlib.Tactic.Linarith\nimport Mathlib.Tactic.Positivity",
        "formal_statement": "theorem real_am_gm_two (a b : ℝ) : 2 * a * b ≤ a ^ 2 + b ^ 2 := by",
        "reference_proof_body": (
            "have h : 0 ≤ (a - b) ^ 2 := by positivity\n"
            "nlinarith"
        ),
    },
    "real_cauchy_schwarz_2d": {
        "id": "real_cauchy_schwarz_2d",
        "title": "二维实数柯西-施瓦茨不等式",
        "category": "不等式",
        "difficulty": "应用",
        "requires_mathlib": True,
        "statement_zh": "对任意实数 a、b、c、d，证明 (ac + bd)² ≤ (a² + b²)(c² + d²)。",
        "theorem_name": "real_cauchy_schwarz_2d",
        "imports": "import Mathlib.Data.Real.Basic\nimport Mathlib.Tactic.Linarith\nimport Mathlib.Tactic.Positivity",
        "formal_statement": "theorem real_cauchy_schwarz_2d (a b c d : ℝ) : (a * c + b * d) ^ 2 ≤ (a ^ 2 + b ^ 2) * (c ^ 2 + d ^ 2) := by",
        "reference_proof_body": (
            "have h : 0 ≤ (a * d - b * c) ^ 2 := by positivity\n"
            "nlinarith"
        ),
    },
    "real_abs_triangle": {
        "id": "real_abs_triangle",
        "title": "实数绝对值三角不等式",
        "category": "数学分析",
        "difficulty": "基础",
        "requires_mathlib": True,
        "statement_zh": "对任意实数 x、y、z，证明 |x - z| ≤ |x - y| + |y - z|。",
        "theorem_name": "real_abs_triangle",
        "imports": "import Mathlib.Data.Real.Basic\nimport Mathlib.Tactic.Ring",
        "formal_statement": "theorem real_abs_triangle (x y z : ℝ) : |x - z| ≤ |x - y| + |y - z| := by",
        "reference_proof_body": (
            "have h : x - z = (x - y) + (y - z) := by ring\n"
            "rw [h]\n"
            "exact abs_add_le (x - y) (y - z)"
        ),
    },
    "real_quadratic_convex_min": {
        "id": "real_quadratic_convex_min",
        "title": "二次凸函数全局下界（配方）",
        "category": "最优化导论",
        "difficulty": "应用",
        "requires_mathlib": True,
        "statement_zh": "对任意实数 x，证明 f(x) = x² - 2x + 4 ≥ 3。",
        "theorem_name": "real_quadratic_convex_min",
        "imports": "import Mathlib.Data.Real.Basic\nimport Mathlib.Tactic.Linarith\nimport Mathlib.Tactic.Positivity\nimport Mathlib.Tactic.Ring",
        "formal_statement": "theorem real_quadratic_convex_min (x : ℝ) : 3 ≤ x ^ 2 - 2 * x + 4 := by",
        "reference_proof_body": (
            "have h : x ^ 2 - 2 * x + 4 = (x - 1) ^ 2 + 3 := by ring\n"
            "have hsq : 0 ≤ (x - 1) ^ 2 := by positivity\n"
            "linarith"
        ),
    },
    "topology_continuous_comp_mathlib": {
        "id": "topology_continuous_comp_mathlib",
        "title": "拓扑空间连续映射复合（Mathlib）",
        "category": "拓扑学",
        "difficulty": "应用",
        "requires_mathlib": True,
        "statement_zh": "设 X、Y、Z 为拓扑空间，若 f : X → Y 与 g : Y → Z 连续，证明 g ∘ f 连续。",
        "theorem_name": "topology_continuous_comp_mathlib",
        "imports": "import Mathlib.Topology.Continuous",
        "formal_statement": "theorem topology_continuous_comp_mathlib {X Y Z : Type*} [TopologicalSpace X] [TopologicalSpace Y] [TopologicalSpace Z] {f : X → Y} {g : Y → Z} (hf : Continuous f) (hg : Continuous g) : Continuous (g ∘ f) := by",
        "reference_proof_body": "exact hg.comp hf",
    },
    "real_eps_le_zero": {
        "id": "real_eps_le_zero",
        "title": "ε-论证：任意 ε>0 有 x≤ε 则 x≤0",
        "category": "数学分析",
        "difficulty": "进阶",
        "requires_mathlib": True,
        "statement_zh": "若实数 x 满足对所有 ε > 0 都有 x ≤ ε，证明 x ≤ 0。",
        "theorem_name": "real_eps_le_zero",
        "imports": "import Mathlib.Data.Real.Basic\nimport Mathlib.Tactic.Linarith",
        "formal_statement": "theorem real_eps_le_zero (x : ℝ) (h : ∀ ε > 0, x ≤ ε) : x ≤ 0 := by",
        "reference_proof_body": (
            "by_contra hlt\n"
            "push_neg at hlt\n"
            "have h1 : x ≤ x / 2 := h (x / 2) (by linarith)\n"
            "linarith"
        ),
    },
    "topology_compact_image": {
        "id": "topology_compact_image",
        "title": "紧集在连续映射下的像仍紧",
        "category": "拓扑学",
        "difficulty": "应用",
        "requires_mathlib": True,
        "statement_zh": "设 X、Y 为拓扑空间，K ⊆ X 为紧集，f : X → Y 连续，证明 f(K) 为紧集。",
        "theorem_name": "topology_compact_image",
        "imports": "import Mathlib.Topology.Compactness.Compact",
        "formal_statement": "theorem topology_compact_image {X Y : Type*} [TopologicalSpace X] [TopologicalSpace Y] {f : X → Y} {K : Set X} (hK : IsCompact K) (hf : Continuous f) : IsCompact (f '' K) := by",
        "reference_proof_body": "exact hK.image hf",
    },
    "topology_open_preimage": {
        "id": "topology_open_preimage",
        "title": "连续映射下开集原像为开集",
        "category": "拓扑学",
        "difficulty": "基础",
        "requires_mathlib": True,
        "statement_zh": "设 f : X → Y 连续，V ⊆ Y 为开集，证明原像 f⁻¹(V) 是 X 中的开集。",
        "theorem_name": "topology_open_preimage",
        "imports": "import Mathlib.Topology.Continuous",
        "formal_statement": "theorem topology_open_preimage {X Y : Type*} [TopologicalSpace X] [TopologicalSpace Y] {f : X → Y} (hf : Continuous f) {V : Set Y} (hV : IsOpen V) : IsOpen (f ⁻¹' V) := by",
        "reference_proof_body": "exact hV.preimage hf",
    },
    "topology_compact_is_closed_t2": {
        "id": "topology_compact_is_closed_t2",
        "title": "Hausdorff 空间中紧集必为闭集",
        "category": "拓扑学",
        "difficulty": "应用",
        "requires_mathlib": True,
        "statement_zh": "设 X 为 Hausdorff 拓扑空间，K ⊆ X 为紧集，证明 K 是闭集。",
        "theorem_name": "topology_compact_is_closed_t2",
        "imports": "import Mathlib.Topology.Separation.Hausdorff",
        "formal_statement": "theorem topology_compact_is_closed_t2 {X : Type*} [TopologicalSpace X] [T2Space X] {K : Set X} (hK : IsCompact K) : IsClosed K := by",
        "reference_proof_body": "exact hK.isClosed",
    },
    "topology_connected_image": {
        "id": "topology_connected_image",
        "title": "连通集在连续映射下的像仍连通",
        "category": "拓扑学",
        "difficulty": "应用",
        "requires_mathlib": True,
        "statement_zh": "设 S ⊆ X 为连通集，f : X → Y 连续，证明 f(S) 仍为连通集。",
        "theorem_name": "topology_connected_image",
        "imports": "import Mathlib.Topology.Connected.Basic",
        "formal_statement": "theorem topology_connected_image {X Y : Type*} [TopologicalSpace X] [TopologicalSpace Y] {f : X → Y} {S : Set X} (hS : IsConnected S) (hf : Continuous f) : IsConnected (f '' S) := by",
        "reference_proof_body": "exact hS.image f hf.continuousOn",
    },
    "analysis_sqrt2_irrational": {
        "id": "analysis_sqrt2_irrational",
        "title": "√2 是无理数",
        "category": "数学分析 · Hardy",
        "difficulty": "基础",
        "requires_mathlib": True,
        "statement_zh": "证明 √2 不是有理数（即 Irrational (Real.sqrt 2)）。",
        "theorem_name": "analysis_sqrt2_irrational",
        "imports": "import Mathlib.Data.Real.Irrational",
        "formal_statement": "theorem analysis_sqrt2_irrational : Irrational (Real.sqrt 2) := by",
        "reference_proof_body": "exact irrational_sqrt_two",
    },
    "analysis_uniform_cont_cauchy": {
        "id": "analysis_uniform_cont_cauchy",
        "title": "一致连续映射将柯西列映为柯西列",
        "category": "数学分析",
        "difficulty": "应用",
        "requires_mathlib": True,
        "statement_zh": "设 f : X → Y 一致连续，若 (uₙ) 为柯西列，证明 (f(uₙ)) 也是柯西列。",
        "theorem_name": "analysis_uniform_cont_cauchy",
        "imports": "import Mathlib.Topology.UniformSpace.Cauchy",
        "formal_statement": "theorem analysis_uniform_cont_cauchy {X Y : Type*} [UniformSpace X] [UniformSpace Y] {f : X → Y} (hf : UniformContinuous f) {u : ℕ → X} (hu : CauchySeq u) : CauchySeq (f ∘ u) := by",
        "reference_proof_body": "exact hf.comp_cauchySeq hu",
    },
    "analysis_limit_unique": {
        "id": "analysis_limit_unique",
        "title": "实数数列极限的唯一性",
        "category": "数学分析 · Hardy",
        "difficulty": "基础",
        "requires_mathlib": True,
        "statement_zh": "若实数数列 (uₙ) 同时收敛于 a 与 b，证明 a = b。",
        "theorem_name": "analysis_limit_unique",
        "imports": "import Mathlib.Topology.Instances.Real.Lemmas",
        "formal_statement": "theorem analysis_limit_unique {u : ℕ → ℝ} {a b : ℝ} (ha : Filter.Tendsto u Filter.atTop (nhds a)) (hb : Filter.Tendsto u Filter.atTop (nhds b)) : a = b := by",
        "reference_proof_body": "exact tendsto_nhds_unique ha hb",
    },
    "analysis_squeeze_theorem": {
        "id": "analysis_squeeze_theorem",
        "title": "数列极限夹逼定理（Squeeze Theorem）",
        "category": "数学分析",
        "difficulty": "应用",
        "requires_mathlib": True,
        "statement_zh": "若 uₙ ≤ vₙ ≤ wₙ 且 uₙ → L、wₙ → L，证明 vₙ → L。",
        "theorem_name": "analysis_squeeze_theorem",
        "imports": "import Mathlib.Order.Filter.AtTopBot.Basic\nimport Mathlib.Topology.Order.Basic\nimport Mathlib.Topology.Instances.Real.Lemmas",
        "formal_statement": "theorem analysis_squeeze_theorem {u v w : ℕ → ℝ} {L : ℝ} (hu : Filter.Tendsto u Filter.atTop (nhds L)) (hw : Filter.Tendsto w Filter.atTop (nhds L)) (huv : ∀ n, u n ≤ v n) (hvw : ∀ n, v n ≤ w n) : Filter.Tendsto v Filter.atTop (nhds L) := by",
        "reference_proof_body": "exact tendsto_of_tendsto_of_tendsto_of_le_of_le hu hw huv hvw",
    },
    "analysis_limit_add": {
        "id": "analysis_limit_add",
        "title": "收敛数列之和的极限等于极限之和",
        "category": "数学分析 · Hardy",
        "difficulty": "基础",
        "requires_mathlib": True,
        "statement_zh": "若实数数列 uₙ → a 且 vₙ → b，证明 uₙ + vₙ → a + b。",
        "theorem_name": "analysis_limit_add",
        "imports": "import Mathlib.Topology.Instances.Real.Lemmas",
        "formal_statement": "theorem analysis_limit_add {u v : ℕ → ℝ} {a b : ℝ} (hu : Filter.Tendsto u Filter.atTop (nhds a)) (hv : Filter.Tendsto v Filter.atTop (nhds b)) : Filter.Tendsto (fun n => u n + v n) Filter.atTop (nhds (a + b)) := by",
        "reference_proof_body": "exact hu.add hv",
    },
    "analysis_summable_tendsto_zero": {
        "id": "analysis_summable_tendsto_zero",
        "title": "级数收敛的必要条件（通项趋于 0）",
        "category": "数学分析",
        "difficulty": "应用",
        "requires_mathlib": True,
        "statement_zh": "若实数级数 ∑ uₙ 收敛（Summable u），证明通项 uₙ → 0。",
        "theorem_name": "analysis_summable_tendsto_zero",
        "imports": "import Mathlib.Topology.Algebra.InfiniteSum.Group\nimport Mathlib.Topology.Instances.Real.Lemmas",
        "formal_statement": "theorem analysis_summable_tendsto_zero {u : ℕ → ℝ} (hu : Summable u) : Filter.Tendsto u Filter.atTop (nhds 0) := by",
        "reference_proof_body": "exact hu.tendsto_cofinite_zero.comp Nat.cofinite_eq_atTop.symm.le",
    },
    "optim_convex_inter": {
        "id": "optim_convex_inter",
        "title": "两个凸集的交集仍为凸集",
        "category": "最优化导论",
        "difficulty": "基础",
        "requires_mathlib": True,
        "statement_zh": "设 s、t 为实向量空间 E 中的凸集，证明其交集 s ∩ t 仍为凸集。",
        "theorem_name": "optim_convex_inter",
        "imports": "import Mathlib.Data.Real.Basic\nimport Mathlib.Analysis.Convex.Basic",
        "formal_statement": "theorem optim_convex_inter {E : Type*} [AddCommMonoid E] [Module ℝ E] {s t : Set E} (hs : Convex ℝ s) (ht : Convex ℝ t) : Convex ℝ (s ∩ t) := by",
        "reference_proof_body": "exact hs.inter ht",
    },
    "optim_convex_local_min_global": {
        "id": "optim_convex_local_min_global",
        "title": "凸函数的局部极小值即全局极小值",
        "category": "最优化导论",
        "difficulty": "进阶",
        "requires_mathlib": True,
        "statement_zh": "设 f : E → ℝ 在凸集 s 上是凸函数，若 a ∈ s 为局部极小点，证明 a 必为全局极小点。",
        "theorem_name": "optim_convex_local_min_global",
        "imports": "import Mathlib.Data.Real.Basic\nimport Mathlib.Analysis.Convex.Extrema",
        "formal_statement": "theorem optim_convex_local_min_global {E : Type*} [AddCommGroup E] [Module ℝ E] [TopologicalSpace E] [IsTopologicalAddGroup E] [ContinuousSMul ℝ E] {s : Set E} {f : E → ℝ} {a : E} (ha : a ∈ s) (hmin : IsLocalMinOn f s a) (hf : ConvexOn ℝ s f) : IsMinOn f s a := by",
        "reference_proof_body": "exact IsMinOn.of_isLocalMinOn_of_convexOn ha hmin hf",
    },
    "optim_convex_combination_bound": {
        "id": "optim_convex_combination_bound",
        "title": "实数凸组合下界保持性质",
        "category": "最优化导论",
        "difficulty": "基础",
        "requires_mathlib": True,
        "statement_zh": "若 m ≤ a、m ≤ b 且 0 ≤ t ≤ 1，证明 m ≤ t·a + (1 - t)·b。",
        "theorem_name": "optim_convex_combination_bound",
        "imports": "import Mathlib.Data.Real.Basic\nimport Mathlib.Tactic.Linarith",
        "formal_statement": "theorem optim_convex_combination_bound (a b t m : ℝ) (ha : m ≤ a) (hb : m ≤ b) (ht0 : 0 ≤ t) (ht1 : t ≤ 1) : m ≤ t * a + (1 - t) * b := by",
        "reference_proof_body": (
            "have h1 : t * m ≤ t * a := mul_le_mul_of_nonneg_left ha ht0\n"
            "have h2 : (1 - t) * m ≤ (1 - t) * b := mul_le_mul_of_nonneg_left hb (by linarith)\n"
            "linarith"
        ),
    },
    "measure_measurable_union_compl": {
        "id": "measure_measurable_union_compl",
        "title": "可测集的补集与并集仍可测",
        "category": "实分析",
        "difficulty": "基础",
        "requires_mathlib": True,
        "statement_zh": "设 A、B 为可测空间 X 中的可测集，证明 Aᶜ ∪ B 也是可测集。",
        "theorem_name": "measure_measurable_union_compl",
        "imports": "import Mathlib.MeasureTheory.MeasurableSpace.Defs",
        "formal_statement": "theorem measure_measurable_union_compl {X : Type*} [MeasurableSpace X] {A B : Set X} (hA : MeasurableSet A) (hB : MeasurableSet B) : MeasurableSet (Aᶜ ∪ B) := by",
        "reference_proof_body": (
            "have hAc : MeasurableSet Aᶜ := hA.compl\n"
            "exact hAc.union hB"
        ),
    },
    "real_am_qm_two": {
        "id": "real_am_qm_two",
        "title": "二元算术-平方平均不等式（AM-QM）",
        "category": "不等式",
        "difficulty": "基础",
        "requires_mathlib": True,
        "statement_zh": "对任意实数 a、b，证明 ((a + b) / 2)² ≤ (a² + b²) / 2。",
        "theorem_name": "real_am_qm_two",
        "imports": "import Mathlib.Data.Real.Basic\nimport Mathlib.Tactic.Linarith\nimport Mathlib.Tactic.Positivity",
        "formal_statement": "theorem real_am_qm_two (a b : ℝ) : ((a + b) / 2) ^ 2 ≤ (a ^ 2 + b ^ 2) / 2 := by",
        "reference_proof_body": (
            "have h : 0 ≤ (a - b) ^ 2 := by positivity\n"
            "nlinarith"
        ),
    },
    "measure_egorov_uniform": {
        "id": "measure_egorov_uniform",
        "title": "Egorov 定理（有限测度空间几乎处处收敛转一致收敛）",
        "category": "实分析",
        "difficulty": "进阶",
        "requires_mathlib": True,
        "statement_zh": "在有限测度空间上，若强可测函数列 fₙ 几乎处处收敛于强可测函数 g，则对任意 ε > 0，存在可测集 t 使 μ(t) ≤ ε 且 fₙ 在 tᶜ 上一致收敛于 g。",
        "theorem_name": "measure_egorov_uniform",
        "imports": "import Mathlib.MeasureTheory.Function.Egorov",
        "formal_statement": "theorem measure_egorov_uniform {α β : Type*} [MeasurableSpace α] [MetricSpace β] {μ : MeasureTheory.Measure α} [MeasureTheory.IsFiniteMeasure μ] {f : ℕ → α → β} {g : α → β} (hf : ∀ n, MeasureTheory.StronglyMeasurable (f n)) (hg : MeasureTheory.StronglyMeasurable g) (hfg : ∀ᵐ x ∂μ, Filter.Tendsto (fun n => f n x) Filter.atTop (nhds (g x))) {ε : ℝ} (hε : 0 < ε) : ∃ t, MeasurableSet t ∧ μ t ≤ ENNReal.ofReal ε ∧ TendstoUniformlyOn f g Filter.atTop tᶜ := by",
        "reference_proof_body": "exact MeasureTheory.tendstoUniformlyOn_of_ae_tendsto' hf hg hfg hε",
    },
    "measure_subadditivity_two": {
        "id": "measure_subadditivity_two",
        "title": "测度有限次可加性（Lusin 例外小测度集控制引理）",
        "category": "实分析",
        "difficulty": "应用",
        "requires_mathlib": True,
        "statement_zh": "对测度空间 (X, μ) 中的任意子集 A、B，证明 μ(A ∪ B) ≤ μ(A) + μ(B)（常用于 Lusin/Egorov 定理合并多个 ε/2 例外集）。",
        "theorem_name": "measure_subadditivity_two",
        "imports": "import Mathlib.MeasureTheory.Measure.MeasureSpace",
        "formal_statement": "theorem measure_subadditivity_two {X : Type*} [MeasurableSpace X] (μ : MeasureTheory.Measure X) (A B : Set X) : μ (A ∪ B) ≤ μ A + μ B := by",
        "reference_proof_body": "exact MeasureTheory.measure_union_le A B",
    },
    "measure_ae_eq_trans_measurable": {
        "id": "measure_ae_eq_trans_measurable",
        "title": "与可测函数几乎处处相等的函数必 μ-几乎处处可测",
        "category": "实分析",
        "difficulty": "进阶",
        "requires_mathlib": True,
        "statement_zh": "若 f : α → β 可测且 f 与 g 关于测度 μ 几乎处处相等（f =ᵐ[μ] g），证明 g 是 μ-几乎处处可测函数（AEMeasurable g μ）。",
        "theorem_name": "measure_ae_eq_trans_measurable",
        "imports": "import Mathlib.MeasureTheory.Measure.AEMeasurable",
        "formal_statement": "theorem measure_ae_eq_trans_measurable {α β : Type*} [MeasurableSpace α] [MeasurableSpace β] {μ : MeasureTheory.Measure α} {f g : α → β} (hf : Measurable f) (hfg : f =ᵐ[μ] g) : AEMeasurable g μ := by",
        "reference_proof_body": "exact hf.aemeasurable.congr hfg",
    },
}

DEFAULT_MATHLIB_WORKSPACES: tuple[Path, ...] = (
    Path.home() / ".math-agent" / "lean-mathlib",
    Path(__file__).resolve().parents[2] / "lean_workspace",
)

for _tid, _tmpl in LOCKED_LEAN_TEMPLATES.items():
    _tmpl.setdefault("requires_mathlib", False)


def resolve_lean_workspace() -> tuple[Path | None, bool]:
    """Return (workspace_path, auto_discovered). Explicit env 'none/disabled/off' turns off discovery."""
    env_val = os.getenv("MATH_AGENT_LEAN_PROJECT", "").strip()
    if env_val.lower() in {"none", "disabled", "off"}:
        return None, False
    if env_val:
        candidate = Path(env_val).expanduser()
        return (candidate, False) if candidate.is_dir() else (None, False)
    for candidate in DEFAULT_MATHLIB_WORKSPACES:
        if (
            candidate.is_dir()
            and ((candidate / "lakefile.toml").is_file() or (candidate / "lakefile.lean").is_file())
            and (candidate / ".lake" / "packages" / "mathlib").is_dir()
        ):
            return candidate, True
    return None, False

_LEAN_VERIFY_CACHE: OrderedDict = OrderedDict()
_LEAN_CACHE_MAX = 128
_LEAN_CACHE_LOCK = threading.Lock()


def clear_lean_verify_cache() -> None:
    with _LEAN_CACHE_LOCK:
        _LEAN_VERIFY_CACHE.clear()


def list_locked_templates() -> list[dict[str, Any]]:
    return [dict(item) for item in LOCKED_LEAN_TEMPLATES.values()]


def check_known_theorem(theorem: str) -> dict:
    source = LEAN_THEOREMS.get(theorem)
    if source is None:
        raise ValueError("只支持已登记的 Lean theorem 模板。")
    lean = shutil.which("lean")
    if not lean:
        return {"status": "unavailable", "theorem": theorem, "reason": "lean_not_found", "evidence_type": "formal_verification"}
    with tempfile.TemporaryDirectory(prefix="math-agent-lean-") as directory:
        path = Path(directory) / "Check.lean"
        path.write_text(source + "\n", encoding="utf-8")
        try:
            completed = subprocess.run([lean, str(path)], capture_output=True, text=True, timeout=8)
        except subprocess.TimeoutExpired:
            return {"status": "tool_timeout", "theorem": theorem, "evidence_type": "formal_verification"}
    output = (completed.stdout + completed.stderr).strip()
    return {
        "status": "formally_verified" if completed.returncode == 0 else "formal_check_failed",
        "theorem": theorem,
        "evidence_type": "formal_verification",
        "method": "lean_fixed_template",
        "details": output or "Lean completed without diagnostics.",
        "assumptions": "仅验证项目登记的固定 Lean theorem 模板。",
    }


def _strip_lean_comments(code: str) -> str:
    """Remove Lean line comments and non-nested block comments for static safety scanning."""
    no_block = re.sub(r"/-.*?-/", " ", code, flags=re.DOTALL)
    return re.sub(r"--[^\n]*", " ", no_block)


def _validate_imports(imports: str) -> list[str]:
    violations: list[str] = []
    for raw_line in (imports or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = re.fullmatch(r"import\s+([A-Za-z0-9_.]+)", line)
        if not match:
            violations.append(f"非法导入行：{line}")
            continue
        mod = match.group(1)
        root = mod.split(".", 1)[0]
        if root not in ALLOWED_IMPORT_PREFIXES:
            violations.append(f"不允许导入模块 {mod}（仅允许 Init / Std / Mathlib）")
    return violations


def validate_lean_safety(proof_body: str, imports: str = "") -> list[str]:
    """Static safety and anti-cheat guardrails applied before invoking Lean."""
    violations: list[str] = []
    text = proof_body or ""
    if not text.strip():
        return ["证明体不能为空"]
    if len(text) > MAX_LEAN_PROOF_LENGTH:
        return [f"证明体长度超过上限（{MAX_LEAN_PROOF_LENGTH} 字符）"]
    violations.extend(_validate_imports(imports))
    stripped = _strip_lean_comments(text)
    for pattern, message in _FORBIDDEN_LEAN_PATTERNS:
        if re.search(pattern, stripped):
            violations.append(message)
    return violations


def validate_locked_signature(
    formal_statement: str,
    theorem_name: str | None = None,
    imports: str = "",
) -> tuple[str, str]:
    """Validate and normalize a locked Lean 4 theorem header ending with ':= by'."""
    header = (formal_statement or "").strip()
    if not header:
        raise ValueError("锁定的 Lean 定理签名不能为空。")
    if len(header) > 4000:
        raise ValueError("锁定的 Lean 定理签名长度不能超过 4000 字符。")
    import_violations = _validate_imports(imports)
    if import_violations:
        raise ValueError("；".join(import_violations))
    stripped = _strip_lean_comments(header)
    for pattern, message in _FORBIDDEN_SIGNATURE_PATTERNS:
        if re.search(pattern, stripped):
            raise ValueError(message)
    match = re.match(r"^\s*theorem\s+([A-Za-z_][A-Za-z0-9_']*)\b", header)
    if not match:
        raise ValueError("锁定签名必须以 'theorem <名称> ...' 开头。")
    extracted_name = match.group(1)
    if theorem_name and theorem_name.strip() and theorem_name.strip() != extracted_name:
        raise ValueError(f"theorem_name ({theorem_name}) 与签名中的名称 ({extracted_name}) 不一致。")
    if re.search(r":=\s*by\s*$", header):
        normalized = header
    elif ":=" in header:
        raise ValueError("锁定签名必须仅包含陈述并以 ':= by' 结尾，不得内联证明体。")
    else:
        normalized = f"{header} := by"
    return normalized, extracted_name


def extract_lean_step_markers(
    proof_body: str,
    header_line_count: int,
    step_metadata: list[dict] | None = None,
) -> list[dict[str, Any]]:
    """Map proof body lines to ordered step markers (have labels, comments, or supplied metadata)."""
    lines = (proof_body or "").splitlines()
    if step_metadata:
        markers: list[dict[str, Any]] = []
        for idx, meta in enumerate(step_metadata, 1):
            start = int(meta.get("line_start") or 0)
            end = int(meta.get("line_end") or start)
            markers.append({
                "step": int(meta.get("step") or idx),
                "label": str(meta.get("lean_label") or meta.get("label") or f"step_{idx}"),
                "original_text": meta.get("original_text") or "",
                "backtranslation_zh": str(meta.get("backtranslation_zh") or "").strip(),
                "line_start": start,
                "line_end": end,
                "tactic_snippet": str(meta.get("lean_code") or meta.get("tactic_snippet") or "").strip(),
                "status": "passed",
                "diagnostics": [],
            })
        return markers

    raw_starts: list[tuple[int, str, str]] = []
    for i, line in enumerate(lines):
        abs_line = header_line_count + 1 + i
        have_m = re.match(r"^\s*have\s+([A-Za-z_][A-Za-z0-9_']*)\b", line)
        if have_m:
            raw_starts.append((abs_line, have_m.group(1), line.strip()))
            continue
        comment_m = re.match(r"^\s*--\s*step\s*(\d+)\s*[:：]?\s*(.*)$", line, flags=re.IGNORECASE)
        if comment_m:
            raw_starts.append((abs_line, f"step_{comment_m.group(1)}", line.strip()))

    if not raw_starts:
        if not lines:
            return []
        return [{
            "step": 1,
            "label": "proof_body",
            "original_text": "",
            "line_start": header_line_count + 1,
            "line_end": header_line_count + len(lines),
            "tactic_snippet": "\n".join(lines).strip()[:400],
            "status": "passed",
            "diagnostics": [],
        }]

    total_end = header_line_count + len(lines)
    markers = []
    for idx, (start_line, label, snippet) in enumerate(raw_starts, 1):
        end_line = raw_starts[idx][0] - 1 if idx < len(raw_starts) else total_end
        markers.append({
            "step": idx,
            "label": label,
            "original_text": "",
            "line_start": start_line,
            "line_end": max(start_line, end_line),
            "tactic_snippet": snippet[:400],
            "status": "passed",
            "diagnostics": [],
        })
    return markers


def parse_axioms_output(output: str, theorem_name: str) -> tuple[bool, list[str], bool]:
    """Parse Lean '#print axioms <theorem>' output and verify only standard axioms are used."""
    if not output:
        return False, [], False
    escaped = re.escape(theorem_name)
    no_ax_match = re.search(rf"'{escaped}'\s+does not depend on any axioms", output)
    if no_ax_match:
        return True, [], True
    dep_match = re.search(rf"'{escaped}'\s+depends on axioms:\s*\[([^\]]*)\]", output)
    if not dep_match:
        return False, [], False
    raw_items = dep_match.group(1).strip()
    axioms = [item.strip() for item in raw_items.split(",") if item.strip()] if raw_items else []
    axioms_ok = all(ax in ALLOWED_STANDARD_AXIOMS for ax in axioms)
    return True, axioms, axioms_ok


_DIAG_HEADER_RE = re.compile(r"^.+?:(\d+):(\d+):\s*(error|warning|info):\s*(.*)$")


def parse_goal_state_block(text: str) -> dict[str, Any] | None:
    """Parse a Lean 4 trace_state or unsolved-goals block into structured hypotheses and target."""
    if not text or "⊢" not in text:
        return None
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    target_idx = next((i for i, ln in enumerate(lines) if "⊢" in ln), -1)
    if target_idx < 0:
        return None
    hypotheses: list[dict[str, str]] = []
    for ln in lines[:target_idx]:
        stripped = ln.strip()
        if stripped.startswith(("unsolved goals", "case ", "error:")):
            continue
        if ":" in stripped:
            name_part, type_part = stripped.split(":", 1)
            hypotheses.append({"name": name_part.strip(), "type": type_part.strip()})
    target_line = lines[target_idx].split("⊢", 1)[1].strip()
    extra_target = " ".join(ln.strip() for ln in lines[target_idx + 1 :] if ln.strip() and not ln.strip().startswith("where"))
    target = f"{target_line} {extra_target}".strip() if extra_target else target_line
    return {"hypotheses": hypotheses, "target": target[:400]}


def _suggest_tactics_for_goal(target: str, imports: str = "") -> list[str]:
    tactics: list[str] = []
    has_mathlib = bool(re.search(r"^\s*import\s+Mathlib\b", imports or "", flags=re.MULTILINE))
    if "→" in target or "∀" in target:
        tactics.append("intro h")
    if "↔" in target or "∧" in target:
        tactics.append("constructor")
    if "∃" in target:
        tactics.extend(["exact ⟨见证, 证明⟩", "refine ⟨?_, ?_⟩"])
    if any(op in target for op in ("≤", "<", "≥", ">", "+", "-")):
        tactics.append("omega")
        if has_mathlib:
            tactics.append("linarith")
    if "=" in target:
        tactics.extend(["rfl", "simp", "rw [...]"])
    if "¬" in target and "intro h" not in tactics:
        tactics.append("intro h")
    if not tactics:
        tactics.extend(["exact ...", "apply ...", "simp"])
    return list(dict.fromkeys(tactics))[:5]


def diagnose_lean_error_zh(message: str, imports: str = "") -> dict[str, Any]:
    """Translate raw Lean 4 compiler diagnostics into structured Chinese feedback and tactic hints."""
    msg = (message or "").strip()
    low = msg.lower()
    has_mathlib = bool(re.search(r"^\s*import\s+Mathlib\b", imports or "", flags=re.MULTILINE))

    if "omega could not prove the goal" in low:
        ce_match = re.search(r"a possible counterexample.*?(?=$)", msg, flags=re.DOTALL | re.IGNORECASE)
        counterexample = ce_match.group(0).strip()[:600] if ce_match else msg[:400]
        return {
            "category": "arithmetic_counterexample",
            "summary_zh": "omega 找到了满足当前前提但不满足该步断言的整数反例，说明此步缺少必要条件或断言本身不成立。",
            "suggested_tactics": ["检查缺失前提条件", "补充不等式边界", "rcases"],
            "counterexample": counterexample,
            "goal_state": None,
        }

    if "unsolved goals" in low or "⊢" in msg:
        goal_state = parse_goal_state_block(msg)
        target = goal_state["target"] if goal_state else ""
        tactics = _suggest_tactics_for_goal(target, imports=imports)
        summary = f"当前步骤尚未闭合，仍需证明目标：{target}" if target else "存在未闭合的证明目标，请补全后续策略。"
        return {
            "category": "unsolved_goal",
            "summary_zh": summary,
            "suggested_tactics": tactics,
            "counterexample": None,
            "goal_state": goal_state,
        }

    if "type mismatch" in low:
        tm = re.search(r"has type\s+(.+?)\s+but is expected to have type\s+(.+?)(?:\n|$)", msg, flags=re.DOTALL)
        if tm:
            got, exp = " ".join(tm.group(1).split())[:120], " ".join(tm.group(2).split())[:120]
            summary = f"类型/命题不匹配：当前给出的是 `{got}`，但这里需要证明 `{exp}`。"
        else:
            summary = "类型/命题不匹配：提供的结论或引理与当前步期望的目标不一致。"
        return {
            "category": "type_mismatch",
            "summary_zh": summary,
            "suggested_tactics": ["检查前提/类型", "rw [...]", "simp"],
            "counterexample": None,
            "goal_state": None,
        }

    if "unknown tactic" in low or "unknown identifier" in low:
        mathlib_tactics = ("linarith", "nlinarith", "ring", "positivity", "field_simp", "norm_num")
        used_ml = next((t for t in mathlib_tactics if re.search(rf"\b{t}\b", msg)), None)
        if used_ml and not has_mathlib:
            return {
                "category": "missing_mathlib_tactic",
                "summary_zh": f"策略 `{used_ml}` 属于 Mathlib，当前仅加载 Lean 4 核心 Init 库。请改用 omega / simp / rw / exact，或配置 MATH_AGENT_LEAN_PROJECT。",
                "suggested_tactics": ["omega", "simp", "rw [...]", "exact"],
                "counterexample": None,
                "goal_state": None,
            }
        ident_m = re.search(r"unknown (?:tactic|identifier)\s+'([^']+)'", msg, flags=re.IGNORECASE)
        ident = ident_m.group(1) if ident_m else ""
        return {
            "category": "unknown_symbol",
            "summary_zh": f"未识别的策略或引理名 `{ident}`，请检查拼写或确认是否在 Lean 4.19 Init 范围内。" if ident else "存在未识别的策略或引理名。",
            "suggested_tactics": ["检查名称拼写", "have", "exact"],
            "counterexample": None,
            "goal_state": None,
        }

    if "failed to synthesize" in low:
        return {
            "category": "typeclass_missing",
            "summary_zh": "类型类实例合成失败，常见原因是混用了 Nat 与 Int 类型或缺少显式类型标注。",
            "suggested_tactics": ["显式标注类型 (: Nat / : Int)", "omega"],
            "counterexample": None,
            "goal_state": None,
        }

    first_line = msg.splitlines()[0][:200] if msg else "编译错误"
    return {
        "category": "compile_error",
        "summary_zh": f"Lean 编译错误：{first_line}",
        "suggested_tactics": ["检查缩进与括号", "拆分小步骤 have"],
        "counterexample": None,
        "goal_state": None,
    }


def parse_lean_diagnostics(
    output: str,
    step_markers: list[dict[str, Any]],
    header_line_count: int,
    imports: str = "",
) -> dict[str, Any]:
    """Parse Lean 4 diagnostics with multiline continuation blocks and attribute them to steps."""
    diagnostics: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in (output or "").splitlines():
        header = _DIAG_HEADER_RE.match(line)
        if header:
            if current is not None:
                diagnostics.append(current)
            current = {
                "line": int(header.group(1)),
                "column": int(header.group(2)),
                "severity": header.group(3),
                "message": header.group(4).strip(),
            }
        elif current is not None:
            if re.match(r"^'.+'\s+(?:depends on axioms|does not depend on any axioms)", line):
                diagnostics.append(current)
                current = None
            elif line.startswith((" ", "\t")) or not line.strip():
                current["message"] = (current["message"] + "\n" + line).rstrip()
            else:
                diagnostics.append(current)
                current = None
    if current is not None:
        diagnostics.append(current)

    unsolved_goals: list[str] = []
    omega_counterexamples: list[str] = []
    diagnoses_zh: list[dict[str, Any]] = []
    errors = [d for d in diagnostics if d["severity"] == "error"]
    first_failed_step: int | None = None

    # Reset step markers cleanly
    steps = [dict(m, status="passed", diagnostics=[], diagnoses=[]) for m in step_markers]
    for err in errors:
        msg = err["message"]
        diag_zh = diagnose_lean_error_zh(msg, imports=imports)
        diagnoses_zh.append(diag_zh)
        if diag_zh.get("counterexample"):
            omega_counterexamples.append(diag_zh["counterexample"])
        if any(k in msg.lower() for k in ("unsolved goals", "could not prove the goal", "⊢")):
            unsolved_goals.append(msg[:800])
        matched = None
        for step in steps:
            if step["line_start"] <= err["line"] <= step["line_end"]:
                matched = step
                break
        if matched is None and steps and err["line"] > header_line_count:
            matched = steps[-1]
        if matched is not None:
            matched["status"] = "failed"
            matched["diagnostics"].append(msg[:600])
            matched["diagnoses"].append(diag_zh)
            if first_failed_step is None or matched["step"] < first_failed_step:
                first_failed_step = matched["step"]

    # Mark subsequent steps as pending if an earlier step failed
    if first_failed_step is not None:
        for step in steps:
            if step["step"] > first_failed_step and step["status"] == "passed":
                step["status"] = "not_reached"

    return {
        "diagnostics": diagnostics,
        "errors": errors,
        "unsolved_goals": unsolved_goals,
        "omega_counterexamples": omega_counterexamples,
        "diagnoses_zh": diagnoses_zh,
        "steps": steps,
        "first_failed_step": first_failed_step,
    }


def _summarize_steps(steps: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "total": len(steps),
        "passed": sum(1 for st in steps if st.get("status") == "passed"),
        "isolated_passed": sum(1 for st in steps if st.get("status") == "isolated_passed"),
        "failed": sum(1 for st in steps if st.get("status") == "failed"),
        "not_reached": sum(1 for st in steps if st.get("status") == "not_reached"),
    }


def probe_step_isolation(
    *,
    header_parts: list[str],
    proof_body: str,
    steps: list[dict[str, Any]],
    first_failed_step: int,
    cmd_prefix: list[str],
    cwd: str | None,
    imports: str,
    timeout_seconds: float,
) -> dict[str, Any]:
    """Read-only diagnostic probe: trace goal state before failure and isolate downstream steps.

    Never alters the overall proof verification status or axioms_ok.
    """
    header_line_count = len(header_parts)
    raw_lines = proof_body.splitlines()
    failed_step_obj = next((st for st in steps if st["step"] == first_failed_step), None)
    if failed_step_obj is None or not raw_lines:
        return {"step_isolation_ran": False, "goal_before_failure": None, "steps": steps}

    # Map original absolute line -> zero-based body index
    fail_start_idx = max(0, failed_step_obj["line_start"] - header_line_count - 1)
    fail_end_idx = min(len(raw_lines) - 1, failed_step_obj["line_end"] - header_line_count - 1)

    probe_lines: list[str] = [*header_parts]
    orig_to_probe_line: dict[int, int] = {}
    probe_cursor = header_line_count + 1
    replaced_failed = False

    idx = 0
    while idx < len(raw_lines):
        if idx == fail_start_idx:
            # Determine indentation of failed step so trace_state aligns cleanly
            indent_match = re.match(r"^(\s*)", raw_lines[idx])
            indent = indent_match.group(1) if indent_match else ""
            probe_lines.append(f"  {indent}trace_state")
            probe_cursor += 1
            block = "\n".join(raw_lines[fail_start_idx : fail_end_idx + 1])
            have_m = re.match(r"^(\s*have\s+[A-Za-z_][A-Za-z0-9_']*\s*:\s*[^=]+?):=\s*(?:by\b)?", block, flags=re.DOTALL)
            if have_m and ":=" in block:
                stub_line = "  " + have_m.group(1).rstrip() + " := by sorry"
                probe_lines.append(stub_line)
                for j in range(fail_start_idx, fail_end_idx + 1):
                    orig_to_probe_line[header_line_count + 1 + j] = probe_cursor
                probe_cursor += 1
                idx = fail_end_idx + 1
                replaced_failed = True
                continue
        ln = raw_lines[idx]
        probe_lines.append(f"  {ln}" if ln.strip() else "")
        orig_to_probe_line[header_line_count + 1 + idx] = probe_cursor
        probe_cursor += 1
        idx += 1

    probe_source = "\n".join(probe_lines) + "\n"
    probe_timeout = max(2.0, min(6.0, float(timeout_seconds)))
    with tempfile.TemporaryDirectory(prefix="math-agent-lean-probe-") as directory:
        path = Path(directory) / "Probe.lean"
        path.write_text(probe_source, encoding="utf-8")
        try:
            completed = subprocess.run(
                [*cmd_prefix, str(path)],
                capture_output=True,
                text=True,
                timeout=probe_timeout,
                cwd=cwd,
            )
        except (subprocess.TimeoutExpired, OSError):
            return {"step_isolation_ran": False, "goal_before_failure": None, "steps": steps}

    # trace_state writes to stdout without line-prefixed file diagnostics
    stdout_text = completed.stdout or ""
    goal_lines = [ln for ln in stdout_text.splitlines() if not _DIAG_HEADER_RE.match(ln)]
    goal_before_failure = parse_goal_state_block("\n".join(goal_lines))

    updated_steps = [dict(st, diagnostics=list(st.get("diagnostics") or []), diagnoses=list(st.get("diagnoses") or [])) for st in steps]
    if replaced_failed:
        combined = (completed.stdout + "\n" + completed.stderr).strip()
        probe_errors: list[dict[str, Any]] = []
        current_err: dict[str, Any] | None = None
        for ln in combined.splitlines():
            h = _DIAG_HEADER_RE.match(ln)
            if h:
                if current_err is not None:
                    probe_errors.append(current_err)
                current_err = {"line": int(h.group(1)), "severity": h.group(3), "message": h.group(4).strip()}
            elif current_err is not None and (ln.startswith((" ", "\t")) or not ln.strip()):
                current_err["message"] = (current_err["message"] + "\n" + ln).rstrip()
            elif current_err is not None:
                probe_errors.append(current_err)
                current_err = None
        if current_err is not None:
            probe_errors.append(current_err)
        probe_errors = [e for e in probe_errors if e["severity"] == "error"]

        for st in updated_steps:
            if st["step"] <= first_failed_step:
                continue
            mapped_lines = [orig_to_probe_line.get(ln) for ln in range(st["line_start"], st["line_end"] + 1)]
            mapped_lines = [ln for ln in mapped_lines if ln is not None]
            if not mapped_lines:
                continue
            lo, hi = min(mapped_lines), max(mapped_lines)
            step_errs = [e for e in probe_errors if lo <= e["line"] <= hi]
            if step_errs:
                st["status"] = "failed"
                st["diagnostics"] = [e["message"][:600] for e in step_errs]
                st["diagnoses"] = [diagnose_lean_error_zh(e["message"], imports=imports) for e in step_errs]
            else:
                st["status"] = "isolated_passed"

    return {
        "step_isolation_ran": True,
        "goal_before_failure": goal_before_failure,
        "steps": updated_steps,
    }


def _extract_top_level_target(formal_statement: str) -> str:
    """Extract proposition after top-level ':' (outside (), {}, []) and before ':= by'."""
    body = re.sub(r":=\s*by\s*$", "", formal_statement.strip())
    depth = 0
    colon_pos = -1
    for i, ch in enumerate(body):
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth = max(0, depth - 1)
        elif ch == ":" and depth == 0:
            colon_pos = i
    if colon_pos < 0:
        return body
    return body[colon_pos + 1 :].strip()


def generate_lean_skeleton(formal_statement: str, imports: str = "") -> dict[str, Any]:
    """Deterministically generate a step-by-step Lean 4 proof skeleton for a locked signature."""
    locked_header, thm_name = validate_locked_signature(formal_statement, imports=imports)
    target = _extract_top_level_target(locked_header)
    lines: list[str] = []
    tips: list[str] = []

    if target.startswith("∀") or "→" in target:
        lines.append("-- step 1: 引入前提与全称变量（根据实际个数调整名称）")
        lines.append("intro h")
        tips.append("先用 intro 引入所有 ∀ 变量和 → 前提。")

    if "↔" in target:
        lines.extend([
            "constructor",
            "· -- 正向证明 (→)",
            "  have step_1 : _ := by",
            "    omega",
            "  exact step_1",
            "· -- 反向证明 (←)",
            "  have step_2 : _ := by",
            "    omega",
            "  exact step_2",
        ])
        tips.append("双条件命题用 constructor 拆为正反两个方向分支。")
    elif "∧" in target and "→" not in target.split("∧", 1)[0]:
        lines.extend([
            "-- step 2: 分别证明合取的两个子结论",
            "have step_1 : _ := by",
            "  omega",
            "have step_2 : _ := by",
            "  omega",
            "exact ⟨step_1, step_2⟩",
        ])
        tips.append("合取目标 A ∧ B 可分别用 have 证明后用 ⟨step_1, step_2⟩ 合并。")
    elif "∃" in target:
        lines.extend([
            "-- step 2: 构造见证对象并验证性质",
            "have step_1 : _ := by",
            "  omega",
            "exact ⟨_, step_1⟩",
        ])
        tips.append("存在命题 ∃ x, P x 需先构造具体见证，再证明性质。")
    else:
        lines.extend([
            "-- step 2: 写下关键中间结论（可增删 have 步）",
            "have step_1 : _ := by",
            "  simp",
            "-- step 3: 闭合最终目标",
            "exact step_1",
        ])
        tips.append("用 have step_k : 命题 := by ... 拆解关键步骤，方便 Lean 分步诊断。")

    return {
        "theorem_name": thm_name,
        "formal_statement": locked_header,
        "target": target,
        "skeleton": "\n".join(lines),
        "suggested_tactics": _suggest_tactics_for_goal(target, imports=imports),
        "tips_zh": tips,
    }


def _check_lean_workspace(imports: str) -> tuple[bool, list[str], str | None, str | None]:
    """Resolve Lean command and cwd; auto-discovers default Mathlib 4 workspace without .env."""
    needs_mathlib = bool(re.search(r"^\s*import\s+Mathlib\b", imports or "", flags=re.MULTILINE))
    workspace, _auto = resolve_lean_workspace()
    if needs_mathlib:
        if workspace is None:
            return False, [], None, "mathlib_workspace_not_configured"
        lake = shutil.which("lake")
        if not lake:
            return False, [], None, "lake_not_found"
        return True, [lake, "env", "lean"], str(workspace), None
    lean = shutil.which("lean")
    if not lean:
        return False, [], None, "lean_not_found"
    return True, [lean], (str(workspace) if workspace is not None else None), None


def verify_locked_lean_proof(
    formal_statement: str,
    proof_body: str,
    *,
    theorem_name: str | None = None,
    imports: str = "",
    timeout_seconds: float = 12.0,
    step_metadata: list[dict] | None = None,
    run_isolation_probe: bool = True,
) -> dict[str, Any]:
    """Verify a proof body under a server-locked Lean 4 theorem signature with safety & axiom checks."""
    started = time.perf_counter()
    normalized_body = textwrap.dedent(proof_body or "").strip("\n")
    try:
        locked_header, thm_name = validate_locked_signature(formal_statement, theorem_name=theorem_name, imports=imports)
    except ValueError as exc:
        return {
            "status": "invalid_signature",
            "evidence_type": "formal_verification",
            "method": "lean_locked_signature",
            "theorem_name": theorem_name,
            "violations": [str(exc)],
            "steps": [],
            "step_summary": _summarize_steps([]),
            "first_failed_step": None,
            "unsolved_goals": [],
            "omega_counterexamples": [],
            "diagnoses_zh": [],
            "goal_before_failure": None,
            "step_isolation_ran": False,
            "axioms": [],
            "axioms_ok": False,
            "details": str(exc),
            "duration_seconds": round(time.perf_counter() - started, 3),
        }

    violations = validate_lean_safety(normalized_body, imports=imports)
    if violations:
        return {
            "status": "safety_rejected",
            "evidence_type": "formal_verification",
            "method": "lean_locked_signature",
            "theorem_name": thm_name,
            "formal_statement": locked_header,
            "violations": violations,
            "steps": [],
            "step_summary": _summarize_steps([]),
            "first_failed_step": None,
            "unsolved_goals": [],
            "omega_counterexamples": [],
            "diagnoses_zh": [],
            "goal_before_failure": None,
            "step_isolation_ran": False,
            "axioms": [],
            "axioms_ok": False,
            "details": "安全与公理护栏拦截：" + "；".join(violations),
            "duration_seconds": round(time.perf_counter() - started, 3),
        }

    import_lines = [ln.strip() for ln in (imports or "").splitlines() if ln.strip()]
    header_parts = [*import_lines, *([""] if import_lines else []), locked_header]
    header_line_count = len(header_parts)
    body_lines = [(f"  {ln}" if ln.strip() else "") for ln in normalized_body.splitlines()]
    assembled = "\n".join([*header_parts, *body_lines, "", f"#print axioms {thm_name}", ""])
    step_markers = extract_lean_step_markers(normalized_body, header_line_count, step_metadata=step_metadata)

    available, cmd_prefix, cwd, reason = _check_lean_workspace(imports)
    if not available:
        return {
            "status": "unavailable",
            "reason": reason,
            "evidence_type": "formal_verification",
            "method": "lean_locked_signature",
            "theorem_name": thm_name,
            "formal_statement": locked_header,
            "assembled_code": assembled,
            "steps": step_markers,
            "step_summary": _summarize_steps(step_markers),
            "first_failed_step": None,
            "unsolved_goals": [],
            "omega_counterexamples": [],
            "diagnoses_zh": [],
            "goal_before_failure": None,
            "step_isolation_ran": False,
            "axioms": [],
            "axioms_ok": False,
            "details": (
                "未发现 Mathlib 4 工作区，请运行 ./scripts/setup_mathlib.sh（免配 .env）或设置 MATH_AGENT_LEAN_PROJECT。"
                if reason == "mathlib_workspace_not_configured"
                else f"Lean 校验环境不可用：{reason}。"
            ),
            "duration_seconds": round(time.perf_counter() - started, 3),
        }

    # Check LRU cache ONLY after verifying Lean workspace availability so mocks are respected.
    cache_key = (
        "\n".join(import_lines),
        locked_header,
        normalized_body,
        tuple(cmd_prefix),
        cwd or "",
        bool(run_isolation_probe),
    )
    if step_metadata is None:
        with _LEAN_CACHE_LOCK:
            cached = _LEAN_VERIFY_CACHE.get(cache_key)
            if cached is not None:
                _LEAN_VERIFY_CACHE.move_to_end(cache_key)
                out_cached = copy.deepcopy(cached)
                out_cached["cache_hit"] = True
                return out_cached

    needs_mathlib = bool(re.search(r"^\s*import\s+Mathlib\b", imports or "", flags=re.MULTILINE))
    timeout = max(45.0, float(timeout_seconds)) if needs_mathlib else max(2.0, min(30.0, float(timeout_seconds)))
    engine, lsp_warm, lsp_uri = "lean_cli", False, None
    returncode, output = 1, ""
    from app.ai.lean_lsp import (
        DEFAULT_MAX_HEARTBEATS,
        LeanLSPError,
        LeanLSPTimeoutError,
        lsp_check_document,
        lsp_enabled,
        lsp_has_warm_slot,
        lsp_plain_goal_at,
    )

    ws_path = Path(cwd) if cwd else None
    # Use warm LSP immediately when this import graph is already hot in memory (or for lightweight Init proofs);
    # use fast batch CLI for cold Mathlib checks so batch runs never pay interactive InfoTree indexing overhead.
    should_use_lsp = lsp_enabled() and (not needs_mathlib or lsp_has_warm_slot(ws_path, imports))
    if should_use_lsp:
        try:
            lsp_res = lsp_check_document(assembled, imports, Path(cwd) if cwd else None, timeout_seconds=timeout)
            returncode, output = int(lsp_res["returncode"]), str(lsp_res["output"]).strip()
            engine, lsp_warm, lsp_uri = "lean_lsp", bool(lsp_res.get("lsp_warm")), lsp_res.get("uri")
        except LeanLSPTimeoutError:
            return {
                "status": "tool_timeout", "engine": "lean_lsp", "lsp_warm": False,
                "evidence_type": "formal_verification", "method": "lean_locked_signature",
                "theorem_name": thm_name, "formal_statement": locked_header, "assembled_code": assembled,
                "steps": step_markers, "step_summary": _summarize_steps(step_markers),
                "first_failed_step": None, "unsolved_goals": [], "omega_counterexamples": [],
                "diagnoses_zh": [], "goal_before_failure": None, "step_isolation_ran": False,
                "axioms": [], "axioms_ok": False, "details": f"Lean 4 LSP 校验超过 {timeout:g} 秒超时。",
                "duration_seconds": round(time.perf_counter() - started, 3),
            }
        except LeanLSPError:
            engine = "lean_cli"

    if engine == "lean_cli":
        with tempfile.TemporaryDirectory(prefix="math-agent-lean-locked-") as directory:
            path = Path(directory) / "Check.lean"
            path.write_text(assembled, encoding="utf-8")
            try:
                completed = subprocess.run(
                    [*cmd_prefix, "-D", f"maxHeartbeats={DEFAULT_MAX_HEARTBEATS}", str(path)],
                    capture_output=True, text=True, timeout=timeout, cwd=cwd,
                )
            except subprocess.TimeoutExpired:
                return {
                    "status": "tool_timeout", "engine": "lean_cli", "lsp_warm": False,
                    "evidence_type": "formal_verification", "method": "lean_locked_signature",
                    "theorem_name": thm_name, "formal_statement": locked_header, "assembled_code": assembled,
                    "steps": step_markers, "step_summary": _summarize_steps(step_markers),
                    "first_failed_step": None, "unsolved_goals": [], "omega_counterexamples": [],
                    "diagnoses_zh": [], "goal_before_failure": None, "step_isolation_ran": False,
                    "axioms": [], "axioms_ok": False, "details": f"Lean 4 内核校验超过 {timeout:g} 秒超时。",
                    "duration_seconds": round(time.perf_counter() - started, 3),
                }
        returncode = completed.returncode
        output = (completed.stdout + "\n" + completed.stderr).strip()

    parsed = parse_lean_diagnostics(output, step_markers, header_line_count, imports=imports)
    found_axioms, axioms, axioms_ok = parse_axioms_output(output, thm_name)
    has_sorry = ("declaration uses 'sorry'" in output) or ("sorryAx" in axioms)
    if has_sorry:
        axioms_ok = False

    steps_out = parsed["steps"]
    goal_before_failure = None
    step_isolation_ran = False

    if returncode == 0:
        if has_sorry or not found_axioms or not axioms_ok:
            status = "axiom_violation"
            details = f"编译通过但公理检查未通过（detected={axioms or 'missing'}）。"
        else:
            status = "formally_verified"
            details = f"Lean 4 内核校验通过，仅依赖标准公理：{axioms or ['无公理依赖']}。"
    elif parsed["unsolved_goals"]:
        status = "formal_goals_remaining"
        details = f"存在未闭合的证明目标（首错步骤：{parsed['first_failed_step'] or '未定位'}）。"
    else:
        status = "formal_check_failed"
        details = parsed["errors"][0]["message"][:600] if parsed["errors"] else (output[:600] or "Lean 校验未通过。")

    if engine == "lean_lsp" and lsp_uri and status in {"formal_goals_remaining", "formal_check_failed"} and parsed["first_failed_step"] is not None:
        fail_step_obj = next((st for st in steps_out if st["step"] == parsed["first_failed_step"]), None)
        if fail_step_obj and fail_step_obj.get("line_start"):
            try:
                raw_g = lsp_plain_goal_at(Path(cwd) if cwd else None, lsp_uri, int(fail_step_obj["line_start"]) - 1, 2)
                g_list = list((raw_g or {}).get("goals") or [])
                if g_list:
                    goal_before_failure = parse_goal_state_block(g_list[0])
            except Exception:
                pass

    has_downstream = any(st["step"] > (parsed["first_failed_step"] or 0) for st in steps_out) if parsed["first_failed_step"] is not None else False
    if (
        run_isolation_probe
        and status in {"formal_goals_remaining", "formal_check_failed"}
        and parsed["first_failed_step"] is not None
        and (has_downstream or goal_before_failure is None)
    ):
        probe = probe_step_isolation(
            header_parts=header_parts,
            proof_body=normalized_body,
            steps=steps_out,
            first_failed_step=parsed["first_failed_step"],
            cmd_prefix=cmd_prefix,
            cwd=cwd,
            imports=imports,
            timeout_seconds=timeout,
        )
        step_isolation_ran = bool(probe.get("step_isolation_ran"))
        if goal_before_failure is None:
            goal_before_failure = probe.get("goal_before_failure")
        if step_isolation_ran:
            steps_out = probe["steps"]

    real_counterexamples: list[dict[str, Any]] = []
    related_counterexamples: list[dict[str, Any]] = []
    if status in {"formal_goals_remaining", "formal_check_failed"} and not parsed["omega_counterexamples"]:
        fail_obj = next((st for st in steps_out if st["step"] == parsed["first_failed_step"]), None)
        fail_snippet = str((fail_obj or {}).get("tactic_snippet") or "")
        try:
            from app.ai.lean_counterexample import probe_real_counterexamples
            ce_out = probe_real_counterexamples(goal_before_failure, fail_snippet, question=locked_header)
            real_counterexamples = list(ce_out.get("real_counterexamples") or [])
            related_counterexamples = list(ce_out.get("related_counterexamples") or [])
        except Exception:
            pass

    result = {
        "status": status,
        "engine": engine,
        "lsp_warm": lsp_warm,
        "evidence_type": "formal_verification",
        "method": "lean_locked_signature",
        "theorem_name": thm_name,
        "formal_statement": locked_header,
        "assembled_code": assembled,
        "steps": steps_out,
        "step_summary": _summarize_steps(steps_out),
        "first_failed_step": parsed["first_failed_step"],
        "unsolved_goals": parsed["unsolved_goals"],
        "omega_counterexamples": parsed["omega_counterexamples"],
        "real_counterexamples": real_counterexamples,
        "related_counterexamples": related_counterexamples,
        "diagnoses_zh": parsed["diagnoses_zh"],
        "goal_before_failure": goal_before_failure,
        "step_isolation_ran": step_isolation_ran,
        "axioms": axioms,
        "axioms_ok": bool(found_axioms and axioms_ok),
        "raw_output": output[:4000],
        "details": details,
        "assumptions": "服务端硬锁定 theorem 签名并强制执行 #print axioms 公理审计。",
        "cache_hit": False,
        "duration_seconds": round(time.perf_counter() - started, 3),
    }

    if step_metadata is None and status in {"formally_verified", "formal_goals_remaining", "formal_check_failed"}:
        with _LEAN_CACHE_LOCK:
            _LEAN_VERIFY_CACHE[cache_key] = copy.deepcopy(result)
            _LEAN_VERIFY_CACHE.move_to_end(cache_key)
            while len(_LEAN_VERIFY_CACHE) > _LEAN_CACHE_MAX:
                _LEAN_VERIFY_CACHE.popitem(last=False)

    return result


_SIG_SYNTAX_CACHE: OrderedDict = OrderedDict()


def check_locked_signature_syntax(formal_statement: str, theorem_name: str | None = None, imports: str = "") -> dict[str, Any]:
    """Quick syntax check of a locked signature header using an internal sorry (never claims proof verification)."""
    locked_header, thm_name = validate_locked_signature(formal_statement, theorem_name=theorem_name, imports=imports)
    available, cmd_prefix, cwd, reason = _check_lean_workspace(imports)
    if not available:
        return {"signature_checked": False, "theorem_name": thm_name, "formal_statement": locked_header, "reason": reason}
    import_lines = [ln.strip() for ln in (imports or "").splitlines() if ln.strip()]
    norm_imp = "\n".join(import_lines)
    if any(
        t["formal_statement"].strip() == locked_header and "\n".join(ln.strip() for ln in (t.get("imports") or "").splitlines() if ln.strip()) == norm_imp
        for t in LOCKED_LEAN_TEMPLATES.values()
    ):
        return {"signature_checked": True, "theorem_name": thm_name, "formal_statement": locked_header, "reason": None}
    sig_key = (norm_imp, locked_header, tuple(cmd_prefix), cwd or "")
    with _LEAN_CACHE_LOCK:
        if sig_key in _SIG_SYNTAX_CACHE:
            return copy.deepcopy(_SIG_SYNTAX_CACHE[sig_key])
    snippet = "\n".join([*import_lines, *([""] if import_lines else []), locked_header, "  sorry", ""])
    needs_mathlib = bool(re.search(r"^\s*import\s+Mathlib\b", imports or "", flags=re.MULTILINE))
    sig_timeout = 35 if needs_mathlib else 10
    from app.ai.lean_lsp import LeanLSPError, LeanLSPTimeoutError, lsp_check_document, lsp_enabled

    has_error, output = True, ""
    used_lsp = False
    if lsp_enabled():
        try:
            lsp_res = lsp_check_document(snippet, imports, Path(cwd) if cwd else None, timeout_seconds=sig_timeout)
            has_error = int(lsp_res["returncode"]) != 0
            output = str(lsp_res["output"]).strip()
            used_lsp = True
        except LeanLSPTimeoutError:
            return {"signature_checked": False, "theorem_name": thm_name, "formal_statement": locked_header, "reason": "timeout"}
        except LeanLSPError:
            used_lsp = False
    if not used_lsp:
        with tempfile.TemporaryDirectory(prefix="math-agent-lean-sig-") as directory:
            path = Path(directory) / "SigCheck.lean"
            path.write_text(snippet, encoding="utf-8")
            try:
                completed = subprocess.run([*cmd_prefix, str(path)], capture_output=True, text=True, timeout=sig_timeout, cwd=cwd)
            except subprocess.TimeoutExpired:
                return {"signature_checked": False, "theorem_name": thm_name, "formal_statement": locked_header, "reason": "timeout"}
        output = (completed.stdout + "\n" + completed.stderr).strip()
        has_error = completed.returncode != 0
    res_out = {
        "signature_checked": not has_error,
        "theorem_name": thm_name,
        "formal_statement": locked_header,
        "reason": output[:600] if has_error else None,
    }
    with _LEAN_CACHE_LOCK:
        _SIG_SYNTAX_CACHE[sig_key] = copy.deepcopy(res_out)
        while len(_SIG_SYNTAX_CACHE) > 128:
            _SIG_SYNTAX_CACHE.popitem(last=False)
    return res_out
