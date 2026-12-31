"""Offline SQLite FTS5 index over local Mathlib 4.19 `.lean` declarations.

Enables zero-API lemma retrieval and verified minimal `import` recommendations
for signature drafting, autoformalization, and the Mini Lean Studio.
"""
from __future__ import annotations

import os
import re
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any

DEFAULT_INDEX_PATH = Path.home() / ".math-agent" / "mathlib_index_v419.sqlite"

ZH_MATHLIB_TERMS: dict[str, tuple[list[str], list[str]]] = {
    "紧集": (["IsCompact", "compact", "image"], ["Mathlib.Topology.Compactness.Compact"]),
    "紧性": (["IsCompact", "compact"], ["Mathlib.Topology.Compactness.Compact"]),
    "开集": (["IsOpen", "preimage"], ["Mathlib.Topology.Continuous"]),
    "闭集": (["IsClosed", "compact"], ["Mathlib.Topology.Separation.Hausdorff"]),
    "Hausdorff": (["T2Space", "isClosed", "unique"], ["Mathlib.Topology.Separation.Hausdorff"]),
    "连续": (["Continuous", "preimage", "comp"], ["Mathlib.Topology.Continuous"]),
    "连通": (["IsConnected", "image"], ["Mathlib.Topology.Connected.Basic"]),
    "一致连续": (["UniformContinuous", "CauchySeq", "comp_cauchySeq"], ["Mathlib.Topology.UniformSpace.Cauchy"]),
    "柯西列": (["CauchySeq", "UniformContinuous"], ["Mathlib.Topology.UniformSpace.Cauchy"]),
    "极限": (["Tendsto", "atTop", "nhds"], ["Mathlib.Topology.Instances.Real.Lemmas"]),
    "夹逼": (["tendsto_of_tendsto_of_tendsto_of_le_of_le", "Tendsto"], ["Mathlib.Topology.Order.Basic", "Mathlib.Topology.Instances.Real.Lemmas"]),
    "级数": (["Summable", "tendsto_cofinite_zero"], ["Mathlib.Topology.Algebra.InfiniteSum.Group", "Mathlib.Topology.Instances.Real.Lemmas"]),
    "无理数": (["Irrational", "irrational_sqrt_two"], ["Mathlib.Data.Real.Irrational"]),
    "√2": (["irrational_sqrt_two", "Real.sqrt"], ["Mathlib.Data.Real.Irrational"]),
    "凸集": (["Convex", "inter"], ["Mathlib.Data.Real.Basic", "Mathlib.Analysis.Convex.Basic"]),
    "凸函数": (["ConvexOn", "IsLocalMinOn", "IsMinOn"], ["Mathlib.Data.Real.Basic", "Mathlib.Analysis.Convex.Extrema"]),
    "局部极小": (["IsLocalMinOn", "IsMinOn", "of_isLocalMinOn_of_convexOn"], ["Mathlib.Data.Real.Basic", "Mathlib.Analysis.Convex.Extrema"]),
    "可测": (["MeasurableSet", "Measurable", "AEMeasurable"], ["Mathlib.MeasureTheory.MeasurableSpace.Defs", "Mathlib.MeasureTheory.Measure.AEMeasurable"]),
    "Egorov": (["tendstoUniformlyOn_of_ae_tendsto", "TendstoUniformlyOn"], ["Mathlib.MeasureTheory.Function.Egorov"]),
    "Lusin": (["StronglyMeasurable", "measure_union_le", "AEMeasurable"], ["Mathlib.MeasureTheory.Measure.MeasureSpace", "Mathlib.MeasureTheory.Measure.AEMeasurable"]),
    "几乎处处": (["ae", "AEMeasurable", "tendstoUniformlyOn_of_ae_tendsto"], ["Mathlib.MeasureTheory.Measure.AEMeasurable", "Mathlib.MeasureTheory.Function.Egorov"]),
    "一致收敛": (["TendstoUniformlyOn", "TendstoUniformly"], ["Mathlib.Topology.UniformSpace.UniformConvergence"]),
    "绝对值": (["abs_add_le", "abs"], ["Mathlib.Data.Real.Basic", "Mathlib.Tactic.Ring"]),
    "导数": (["HasDerivAt", "deriv"], ["Mathlib.Analysis.Calculus.Deriv.Basic"]),
    "柯西-施瓦茨": (["sq", "linarith", "nlinarith"], ["Mathlib.Data.Real.Basic", "Mathlib.Tactic.Linarith", "Mathlib.Tactic.Positivity"]),
    "不等式": (["linarith", "nlinarith", "positivity"], ["Mathlib.Data.Real.Basic", "Mathlib.Tactic.Linarith", "Mathlib.Tactic.Positivity"]),
    "实数": (["Real", "ℝ"], ["Mathlib.Data.Real.Basic"]),
}


def resolve_index_path() -> Path:
    env = os.getenv("MATH_AGENT_MATHLIB_INDEX_PATH", "").strip()
    return Path(env).expanduser() if env else DEFAULT_INDEX_PATH


def mathlib_index_stats() -> dict[str, Any]:
    path = resolve_index_path()
    if not path.is_file():
        return {"ready": False, "path": str(path), "count": 0, "built_at": None}
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            count = int(conn.execute("SELECT COUNT(*) FROM declarations").fetchone()[0])
            row = conn.execute("SELECT value FROM meta WHERE key='built_at'").fetchone()
            return {"ready": count > 0, "path": str(path), "count": count, "built_at": row[0] if row else None}
        finally:
            conn.close()
    except Exception:
        return {"ready": False, "path": str(path), "count": 0, "built_at": None}

_DECL_RE = re.compile(r"^(?:protected\s+|private\s+|noncomputable\s+)*(theorem|lemma|def|structure)\s+([A-Za-z_][A-Za-z0-9_.']*)\b(.*)$")
_NS_RE = re.compile(r"^namespace\s+([A-Za-z_][A-Za-z0-9_.']*)\b")
_END_RE = re.compile(r"^end(?:\s+([A-Za-z_][A-Za-z0-9_.']*))?\s*$")


def _module_domain_weight(mod: str) -> float:
    if any(k in mod for k in ("Mathlib.Topology.", "Mathlib.Analysis.", "Mathlib.MeasureTheory.", "Mathlib.Data.Real.")):
        return 1.8
    if any(k in mod for k in ("Mathlib.Order.", "Mathlib.Algebra.", "Mathlib.Data.Nat.", "Mathlib.Data.Int.", "Mathlib.NumberTheory.")):
        return 1.3
    return 0.8 if "Mathlib.Tactic." in mod else 1.0


def _extract_declarations(file_path: Path, mod: str) -> list[tuple[str, str, str, str, str, float]]:
    text = file_path.read_text(encoding="utf-8", errors="ignore")
    weight = _module_domain_weight(mod)
    rows: list[tuple[str, str, str, str, str, float]] = []
    ns_stack: list[str] = []
    doc_buf: list[str] = []
    in_doc = False
    for raw in text.splitlines():
        s = raw.strip()
        if s.startswith("/--"):
            in_doc = not s.endswith("-/")
            doc_buf = [s[3:-2].strip() if not in_doc else s[3:].strip()]
            continue
        if in_doc:
            if s.endswith("-/"):
                doc_buf.append(s[:-2].strip())
                in_doc = False
            else:
                doc_buf.append(s)
            continue
        if ns_m := _NS_RE.match(s):
            ns_stack.append(ns_m.group(1))
            doc_buf = []
            continue
        if end_m := _END_RE.match(s):
            if ns_stack and (not end_m.group(1) or ns_stack[-1] == end_m.group(1)):
                ns_stack.pop()
            doc_buf = []
            continue
        if m := _DECL_RE.match(s):
            kind, short_name, sig = m.group(1), m.group(2), m.group(3).strip()[:220]
            full_name = f"{'.'.join(ns_stack)}.{short_name}" if ns_stack and "." not in short_name else short_name
            doc = " ".join(x for x in doc_buf if x)[:200]
            rows.append((full_name, kind, mod, sig, doc, weight))
            doc_buf = []
        elif s and not s.startswith(("@[", "--")):
            doc_buf = []
    return rows


def build_mathlib_index(workspace: Path | None = None, index_path: Path | None = None, force: bool = False) -> dict[str, Any]:
    from app.ai.lean_check import resolve_lean_workspace
    ws = workspace or resolve_lean_workspace()[0]
    if ws is None:
        return {"ready": False, "reason": "mathlib_workspace_not_configured", "count": 0}
    ml_dir = ws / ".lake" / "packages" / "mathlib" / "Mathlib"
    if not ml_dir.is_dir():
        return {"ready": False, "reason": "mathlib_source_missing", "count": 0}
    target = index_path or resolve_index_path()
    if target.is_file() and not force:
        st = mathlib_index_stats() if index_path is None else {"ready": True}
        if st.get("ready"):
            return st
    t0 = time.perf_counter()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".mathlib_idx_", suffix=".sqlite", dir=str(target.parent))
    os.close(fd)
    conn = sqlite3.connect(tmp_name)
    try:
        conn.executescript(
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);"
            "CREATE TABLE declarations (id INTEGER PRIMARY KEY, name TEXT, kind TEXT, module TEXT, signature TEXT, docstring TEXT, weight REAL);"
            "CREATE VIRTUAL TABLE declarations_fts USING fts5(name, module, signature, docstring, content='declarations', content_rowid='id');"
        )
        batch: list[tuple[str, str, str, str, str, float]] = []
        for f in ml_dir.rglob("*.lean"):
            mod = "Mathlib." + ".".join(f.relative_to(ml_dir).with_suffix("").parts)
            batch.extend(_extract_declarations(f, mod))
        conn.executemany("INSERT INTO declarations (name, kind, module, signature, docstring, weight) VALUES (?,?,?,?,?,?)", batch)
        conn.execute("INSERT INTO declarations_fts(declarations_fts) VALUES('rebuild')")
        built_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", [("built_at", built_at), ("count", str(len(batch))), ("workspace", str(ws))])
        conn.commit()
    finally:
        conn.close()
    os.replace(tmp_name, target)
    return {"ready": True, "path": str(target), "count": len(batch), "built_at": built_at, "duration_seconds": round(time.perf_counter() - t0, 2)}


def _module_exists(mod: str, workspace: Path | None) -> bool:
    if workspace is None or not mod.startswith("Mathlib."):
        return False
    rel = Path(*mod.split(".")[1:]).with_suffix(".lean")
    return (workspace / ".lake" / "packages" / "mathlib" / "Mathlib" / rel).is_file()


def _expand_query_tokens(query: str) -> tuple[list[str], list[str]]:
    tokens: list[str] = []
    mods: list[str] = []
    q = query or ""
    for zh, (eng_list, mod_list) in ZH_MATHLIB_TERMS.items():
        if zh in q:
            tokens.extend(eng_list)
            mods.extend(mod_list)
    for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_']{1,}", q):
        if tok not in {"theorem", "lemma", "def", "by", "import", "Mathlib"}:
            tokens.append(tok)
    return list(dict.fromkeys(tokens))[:12], list(dict.fromkeys(mods))


def recommend_mathlib_imports(question: str, *, max_imports: int = 4, workspace: Path | None = None) -> list[str]:
    from app.ai.lean_check import resolve_lean_workspace
    ws = workspace or resolve_lean_workspace()[0]
    _tokens, candidate_mods = _expand_query_tokens(question)
    verified = [m for m in candidate_mods if _module_exists(m, ws)]
    if not verified and ws is not None:
        res = search_mathlib_lemmas(question, limit=4, auto_build=False)
        for item in res.get("items") or []:
            mod = str(item.get("module") or "")
            if mod and mod not in verified and _module_exists(mod, ws):
                verified.append(mod)
    return verified[:max(1, int(max_imports))]


def search_mathlib_lemmas(query: str, *, limit: int = 8, auto_build: bool = True, index_path: Path | None = None) -> dict[str, Any]:
    target = index_path or resolve_index_path()
    if not target.is_file() and auto_build:
        build_mathlib_index(index_path=target)
    tokens, hint_mods = _expand_query_tokens(query)
    if not target.is_file() or not tokens:
        return {"items": [], "recommended_imports": hint_mods[:4], "index_ready": target.is_file(), "query_tokens": tokens}
    fts_expr = " OR ".join(f'"{t}"*' for t in tokens)
    conn = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
    try:
        sql = (
            "SELECT d.name, d.kind, d.module, d.signature, d.docstring, "
            "(bm25(declarations_fts) / MAX(d.weight, 0.5)) AS score "
            "FROM declarations_fts JOIN declarations d ON d.id = declarations_fts.rowid "
            "WHERE declarations_fts MATCH ? ORDER BY score ASC LIMIT ?"
        )
        rows = conn.execute(sql, (fts_expr, max(1, min(30, int(limit))))).fetchall()
    except sqlite3.OperationalError:
        rows = []
    finally:
        conn.close()
    items = [{"name": r[0], "kind": r[1], "module": r[2], "signature": r[3], "docstring": r[4]} for r in rows]
    rec = list(dict.fromkeys([*hint_mods, *(it["module"] for it in items)]))[:4]
    return {"items": items, "recommended_imports": rec, "index_ready": True, "query_tokens": tokens}
