"""Curated classic counterexamples catalog for Analysis, Linear Algebra, and Optimization."""
from __future__ import annotations

from typing import Any


COUNTEREXAMPLES: list[dict[str, Any]] = [
    {
        "id": "same_eigenvalues_not_similar",
        "domain": "linear_algebra",
        "title": "特征值相同但矩阵不相似",
        "refuted_claim": "若两个方阵具有相同的特征值（含代数重数），则它们一定相似。",
        "example": "A = [[1, 0], [0, 1]] 与 B = [[1, 1], [0, 1]]",
        "why_counterexample": "二者特征多项式均为 (λ−1)²，特征值均为 1（代数重数 2）；但 A 的特征值几何重数为 2（可对角化），B 的几何重数为 1（Jordan 块，不可对角化），因此不相似。",
        "keywords": ["特征值", "相似", "对角化", "Jordan", "矩阵", "eigenvalue", "similar"],
        "sympy_verifiable": True,
        "verify_matrices": [[[1, 0], [0, 1]], [[1, 1], [0, 1]]],
    },
    {
        "id": "matrix_zero_divisors",
        "domain": "linear_algebra",
        "title": "非零矩阵乘积为零矩阵（零因子）",
        "refuted_claim": "若 AB = 0，则 A = 0 或 B = 0。",
        "example": "A = [[0, 1], [0, 0]], B = [[0, 1], [0, 0]]（或 A = [[1, 0], [0, 0]], B = [[0, 0], [0, 1]]）",
        "why_counterexample": "A、B 均非零，但 AB = 0。矩阵环存在零因子，不能像实数那样直接消去非零因子。",
        "keywords": ["零矩阵", "零因子", "消去律", "乘积", "矩阵", "AB=0"],
        "sympy_verifiable": True,
        "verify_matrices": [[[1, 0], [0, 0]], [[0, 0], [0, 1]]],
    },
    {
        "id": "non_commuting_matrices",
        "domain": "linear_algebra",
        "title": "矩阵乘法不可交换",
        "refuted_claim": "对任意同阶方阵 A、B，都有 AB = BA。",
        "example": "A = [[1, 0], [0, 0]], B = [[0, 1], [0, 0]]",
        "why_counterexample": "AB = [[0, 1], [0, 0]]，而 BA = [[0, 0], [0, 0]]，故 AB ≠ BA。",
        "keywords": ["交换律", "可交换", "矩阵乘法", "AB=BA", "commute"],
        "sympy_verifiable": True,
        "verify_matrices": [[[1, 0], [0, 0]], [[0, 1], [0, 0]]],
    },
    {
        "id": "continuous_nowhere_differentiable",
        "domain": "analysis",
        "title": "连续但不可微（局部与全局）",
        "refuted_claim": "连续函数必然处处可导（或至多有限点不可导）。",
        "example": "局部经典例：f(x) = |x| 在 x = 0；全局经典例：Weierstrass 函数 Σ aⁿ cos(bⁿ π x)（0 < a < 1，b 为奇数，ab > 1 + 3π/2）。",
        "why_counterexample": "|x| 在 x = 0 处左右导数分别为 -1 和 1 不相等；Weierstrass 函数一致收敛故连续，但在任意点均不可导。",
        "keywords": ["连续", "可导", "不可微", "Weierstrass", "绝对值", "differentiable"],
        "sympy_verifiable": False,
    },
    {
        "id": "pointwise_limit_not_continuous",
        "domain": "analysis",
        "title": "逐点收敛的连续函数列极限不连续",
        "refuted_claim": "若连续函数列 fₙ 逐点收敛于 f，则 f 仍连续。",
        "example": "fₙ(x) = xⁿ，定义在 [0, 1] 上。",
        "why_counterexample": "每项 xⁿ 在 [0, 1] 上连续，但逐点极限 f(x) = 0（x ∈ [0,1)），f(1) = 1，在 x = 1 处间断；原因在于收敛不是一致收敛。",
        "keywords": ["逐点收敛", "一致收敛", "连续", "函数列", "极限", "pointwise", "uniform"],
        "sympy_verifiable": False,
    },
    {
        "id": "series_term_zero_divergent",
        "domain": "analysis",
        "title": "通项趋于零但级数发散",
        "refuted_claim": "若 lim aₙ = 0，则级数 Σ aₙ 收敛。",
        "example": "调和级数 Σ 1/n。",
        "why_counterexample": "aₙ = 1/n → 0，但按 2ᵏ 分组每组和 ≥ 1/2，部分和无界故发散。aₙ → 0 只是级数收敛的必要条件，非充分条件。",
        "keywords": ["级数", "发散", "收敛", "调和级数", "通项", "harmonic", "series"],
        "sympy_verifiable": False,
    },
    {
        "id": "derivative_zero_not_extremum",
        "domain": "analysis",
        "title": "导数为零但不是极值点",
        "refuted_claim": "若 f'(x₀) = 0，则 x₀ 必为 f 的局部极值点。",
        "example": "f(x) = x³ 在 x₀ = 0 处。",
        "why_counterexample": "f'(0) = 0 且 f''(0) = 0，但 f 在 0 两侧严格递增，故 x₀ = 0 是拐点而非极值点。",
        "keywords": ["导数为零", "极值", "驻点", "拐点", "x^3", "extremum"],
        "sympy_verifiable": False,
    },
    {
        "id": "saddle_point_gradient_zero",
        "domain": "optimization",
        "title": "梯度为零但非极值（鞍点）",
        "refuted_claim": "多元可微函数满足 ∇f(x*) = 0，则 x* 必为局部极小或极大值点。",
        "example": "f(x, y) = x² − y² 在 (0, 0) 处。",
        "why_counterexample": "∇f(0, 0) = (0, 0)，Hessian H = diag(2, -2) 特征值一正一负（不定），沿 x 方向极小、沿 y 方向极大，为典型鞍点。",
        "keywords": ["梯度", "驻点", "鞍点", "Hessian", "不定", "最优化", "extremum", "saddle"],
        "sympy_verifiable": True,
        "expression": "x^2 - y^2",
    },
    {
        "id": "bounded_not_compact",
        "domain": "analysis",
        "title": "有界但非紧致集合（ℝⁿ 中未闭）",
        "refuted_claim": "ℝ 中任意有界集合都存在收敛于该集合内的子列（或连续函数必达最值）。",
        "example": "集合 (0, 1) 与函数 f(x) = 1/x（或 f(x) = x）。",
        "why_counterexample": "(0, 1) 有界但非闭集，数列 1/n 收敛于 0 ∉ (0, 1)；f(x) = x 在 (0, 1) 上无最大值与最小值，不满足 Heine-Borel 紧致性条件。",
        "keywords": ["紧致", "有界", "闭集", "最值", "Heine-Borel", "compact"],
        "sympy_verifiable": False,
    },
    {
        "id": "continuous_bijection_bad_inverse",
        "domain": "analysis",
        "title": "连续双射的逆映射不一定连续",
        "refuted_claim": "若 f : X → Y 是连续双射，则 f⁻¹ 必然连续（即同胚）。",
        "example": "f : [0, 2π) → S¹，f(t) = (cos t, sin t)。",
        "why_counterexample": "f 是连续双射，但定义域 [0, 2π) 不是紧致空间；当点沿单位圆趋近 (1, 0)⁻ 时，原像趋近 2π 而非 0，故 f⁻¹ 在 (1, 0) 不连续。",
        "keywords": ["连续双射", "同胚", "逆映射", "紧致", "bijection", "homeomorphism"],
        "sympy_verifiable": False,
    },
    {
        "id": "convex_nonsmooth_nonunique_grad",
        "domain": "optimization",
        "title": "凸函数在极小点未必可微（需次梯度）",
        "refuted_claim": "凸函数的全局极小点必定满足 ∇f(x*) = 0。",
        "example": "f(x) = |x|（L1 范数）在 x* = 0。",
        "why_counterexample": "f 是凸函数且在 x* = 0 取得唯一全局最小值，但在 0 处不可微；最优性条件应推广为 0 ∈ ∂f(x*) = [-1, 1]。",
        "keywords": ["凸函数", "次梯度", "极小点", "不可微", "L1", "convex", "subgradient"],
        "sympy_verifiable": False,
    },
    {
        "id": "mixed_partials_not_equal",
        "domain": "analysis",
        "title": "二阶混合偏导存在但不相等",
        "refuted_claim": "只要 f_xy 和 f_yx 存在，就一定有 f_xy = f_yx。",
        "example": "Peano 反例：f(x, y) = xy(x²−y²)/(x²+y²)（(x,y)≠(0,0)），f(0,0) = 0。",
        "why_counterexample": "在原点处 f_xy(0,0) = -1 而 f_yx(0,0) = 1；Schwarz/Clairaut 定理需要混合偏导在邻域内连续这一充分条件。",
        "keywords": ["混合偏导", "偏导", "Clairaut", "Schwarz", "二阶偏导", "Peano"],
        "sympy_verifiable": False,
    },
]


def search_counterexamples(
    query: str,
    domain: str | None = None,
    limit: int = 4,
) -> dict[str, Any]:
    """Search curated counterexamples by keyword overlap and optional domain filter."""
    text = (query or "").strip().casefold()
    pool = [item for item in COUNTEREXAMPLES if (not domain or item["domain"] == domain)]
    if not text:
        items = pool[: max(1, min(limit, 12))]
        return {"query": query, "domain": domain, "total": len(items), "items": items}

    scored: list[tuple[int, dict[str, Any]]] = []
    for item in pool:
        hay = " ".join([item["title"], item["refuted_claim"], item["why_counterexample"], *item["keywords"]]).casefold()
        score = 0
        for kw in item["keywords"]:
            if kw.casefold() in text:
                score += 4
        for token in text.replace("，", " ").replace("。", " ").replace("？", " ").split():
            if len(token) >= 2 and token in hay:
                score += 2
        # CJK 2-gram fallback overlap for continuous Chinese sentences
        if score == 0:
            for i in range(len(text) - 1):
                bg = text[i : i + 2]
                if bg.strip() and bg in hay:
                    score += 1
        if score > 0:
            scored.append((score, item))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    items = [item for _, item in scored[: max(1, min(limit, 12))]]
    return {
        "query": query,
        "domain": domain,
        "total": len(items),
        "items": items,
        "disclaimer": "反例库仅覆盖经典已登记反例；未命中不代表原命题成立。",
    }
