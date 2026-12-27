from __future__ import annotations

import importlib.util
import shutil
import subprocess


def _command_status(command: str, version_args: list[str] | None = None) -> dict:
    path = shutil.which(command)
    if not path:
        return {"available": False, "reason": "command_not_found"}
    try:
        result = subprocess.run([path, *(version_args or ["--version"])], capture_output=True, text=True, timeout=3)
        output = (result.stdout or result.stderr).strip().splitlines()
        return {"available": result.returncode == 0, "path": path, "version": output[0][:240] if output else None, "reason": None if result.returncode == 0 else "command_failed"}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "path": path, "reason": type(exc).__name__}


def capability_snapshot() -> dict:
    from app.ai.lean_check import LOCKED_LEAN_TEMPLATES, resolve_lean_workspace
    from app.ai.lean_lsp import lsp_status_snapshot

    index_stats = {"ready": False, "count": 0}
    try:
        from app.ai.mathlib_index import mathlib_index_stats
        index_stats = mathlib_index_stats()
    except Exception:
        pass

    python_tools = {name: {"available": importlib.util.find_spec(name) is not None} for name in ("sympy", "osqp", "cvxpy")}
    commands = {"lean": _command_status("lean"), "sage": _command_status("sage")}
    sympy_available = python_tools["sympy"]["available"]
    workspace, auto_discovered = resolve_lean_workspace()
    return {
        "tools": {**python_tools, **commands},
        "bounded_sympy": {
            "available": sympy_available,
            "operations": [
                "limit",
                "symbolic_differentiate",
                "indefinite_integral",
                "definite_integral",
                "series",
                "matrix_analysis",
                "solve_linear_system",
                "solve_ode",
                "solve_equation",
                "multivariate_analysis",
                "lagrange_kkt",
                "check_equivalence",
            ] if sympy_available else [],
        },
        "formal_verification": {
            "lean": commands["lean"],
            "sage": commands["sage"],
            "locked_signature_review": True,
            "template_count": len(LOCKED_LEAN_TEMPLATES),
            "mathlib_workspace_configured": workspace is not None,
            "mathlib_auto_discovered": bool(workspace is not None and auto_discovered),
            "mathlib_workspace_path": str(workspace) if workspace is not None else None,
            "mathlib_index_ready": bool(index_stats.get("ready")),
            "mathlib_index_count": int(index_stats.get("count") or 0),
            **lsp_status_snapshot(),
        },
        "disclaimer": "available 表示运行时探测到工具，不表示任意数学结论已经验证。",
    }
