"""Warm Lean 4 LSP client (`lean --server`) with LRU virtual document reuse.

Reuses preloaded Mathlib environments across requests so incremental edits
verify in ~0.2s instead of cold-starting `lake env lean` each time.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import shutil
import signal
import subprocess
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

MAX_VIRTUAL_DOCS = max(1, int(os.getenv("MATH_AGENT_LEAN_LSP_MAX_DOCS", "1") or "1"))
DEFAULT_MAX_HEARTBEATS = 200000
_LSP_CLIENTS: dict[str, "LeanLSPClient"] = {}
_POOL_LOCK = threading.Lock()


class LeanLSPError(RuntimeError):
    """Raised when the Lean 4 LSP server fails or exits unexpectedly."""


class LeanLSPTimeoutError(LeanLSPError):
    """Raised when a Lean 4 LSP request exceeds its deadline."""


def lsp_enabled() -> bool:
    val = os.getenv("MATH_AGENT_LEAN_LSP", "1").strip().lower()
    return val not in {"0", "false", "no", "off", "disabled"}


def _build_server_cmd(workspace: Path | None) -> tuple[list[str], str | None]:
    hb = ["-D", f"maxHeartbeats={DEFAULT_MAX_HEARTBEATS}"]
    if workspace is not None and shutil.which("lake"):
        return [shutil.which("lake") or "lake", "env", "lean", "--server", *hb], str(workspace)
    lean = shutil.which("lean")
    if not lean:
        raise LeanLSPError("lean_not_found")
    return [lean, "--server", *hb], str(workspace) if workspace is not None else None


def _lsp_severity_name(code: int | None) -> str:
    return {1: "error", 2: "warning", 3: "info", 4: "hint"}.get(code or 1, "error")


def _format_diag_line(uri: str, diag: dict[str, Any]) -> str:
    start = (diag.get("range") or {}).get("start") or {}
    line = int(start.get("line", 0)) + 1
    col = int(start.get("character", 0)) + 1
    sev = _lsp_severity_name(diag.get("severity"))
    msg = str(diag.get("message") or "").strip()
    return f"{uri}:{line}:{col}: {sev}: {msg}"


class LeanLSPClient:
    """Thread-safe synchronous facade over a single `lean --server` process."""

    def __init__(self, workspace: Path | None) -> None:
        self.workspace = workspace
        self._proc: subprocess.Popen[bytes] | None = None
        self._reader: threading.Thread | None = None
        self._io_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._diags: dict[tuple[str, int], list[dict[str, Any]]] = {}
        self._docs: OrderedDict[str, tuple[str, int, str]] = OrderedDict()
        self._evictions = 0
        self._closed = False
        self._started_at: float | None = None

    def _uri_for_key(self, slot_key: str) -> str:
        base = self.workspace if self.workspace is not None else Path("/tmp")
        return (base / f"_ma_lsp_{slot_key}.lean").as_uri()

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _send_raw(self, msg: dict[str, Any]) -> None:
        if not self.is_running() or self._proc is None or self._proc.stdin is None:
            raise LeanLSPError("Lean LSP 进程未运行。")
        body = json.dumps(msg, ensure_ascii=False).encode("utf-8")
        frame = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
        with self._io_lock:
            self._proc.stdin.write(frame)
            self._proc.stdin.flush()

    def _reader_loop(self, proc: subprocess.Popen[bytes]) -> None:
        assert proc.stdout is not None
        try:
            while proc.poll() is None:
                headers: dict[str, str] = {}
                while True:
                    line = proc.stdout.readline()
                    if not line:
                        return
                    if line in (b"\r\n", b"\n"):
                        break
                    if b":" in line:
                        k, v = line.decode("ascii", errors="ignore").split(":", 1)
                        headers[k.strip().lower()] = v.strip()
                length = int(headers.get("content-length", "0"))
                if length <= 0:
                    continue
                payload = proc.stdout.read(length)
                if len(payload) < length:
                    return
                msg = json.loads(payload.decode("utf-8", errors="replace"))
                self._handle_message(msg)
        except Exception:
            pass
        finally:
            self._fail_all_pending("Lean LSP 输出流已断开。")

    def _fail_all_pending(self, reason: str) -> None:
        with self._state_lock:
            for ev, box in list(self._pending.values()):
                box["error"] = reason
                ev.set()
            self._pending.clear()

    def _handle_message(self, msg: dict[str, Any]) -> None:
        if "id" in msg and ("result" in msg or "error" in msg):
            with self._state_lock:
                entry = self._pending.pop(int(msg["id"]), None)
            if entry is not None:
                entry[1]["msg"] = msg
                entry[0].set()
            return
        if msg.get("method") == "textDocument/publishDiagnostics":
            p = msg.get("params") or {}
            uri, ver = str(p.get("uri") or ""), p.get("version")
            if uri and ver is not None:
                with self._state_lock:
                    self._diags[(uri, int(ver))] = list(p.get("diagnostics") or [])

    def _request(self, method: str, params: dict[str, Any], timeout: float) -> Any:
        with self._state_lock:
            req_id = self._next_id
            self._next_id += 1
            ev, box = threading.Event(), {}
            self._pending[req_id] = (ev, box)
        try:
            self._send_raw({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        except Exception:
            with self._state_lock:
                self._pending.pop(req_id, None)
            raise
        if not ev.wait(timeout=max(0.5, float(timeout))):
            with self._state_lock:
                self._pending.pop(req_id, None)
            self.stop()
            raise LeanLSPTimeoutError(f"Lean LSP 请求 {method} 超过 {timeout:g}s 超时。")
        if "error" in box:
            self.stop()
            raise LeanLSPError(str(box["error"]))
        resp = box.get("msg") or {}
        if "error" in resp:
            raise LeanLSPError(str(resp["error"]))
        return resp.get("result")

    def start(self, timeout: float = 15.0) -> None:
        if self.is_running():
            return
        cmd, cwd = _build_server_cmd(self.workspace)
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=cwd,
            start_new_session=True,
        )
        self._started_at = time.monotonic()
        self._docs.clear()
        self._diags.clear()
        self._evictions = 0
        self._reader = threading.Thread(target=self._reader_loop, args=(self._proc,), daemon=True)
        self._reader.start()
        root_uri = (self.workspace if self.workspace is not None else Path("/tmp")).as_uri()
        self._request("initialize", {"processId": os.getpid(), "rootUri": root_uri, "capabilities": {}}, timeout)
        self._send_raw({"jsonrpc": "2.0", "method": "initialized", "params": {}})

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                pgid = os.getpgid(proc.pid)
                os.killpg(pgid, signal.SIGTERM)
                proc.wait(timeout=2)
            except Exception:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        with self._state_lock:
            self._docs.clear()
            self._diags.clear()
        self._fail_all_pending("Lean LSP 已停止。")

    def sync_document(self, source: str, imports: str, timeout: float = 30.0) -> tuple[str, int, list[dict[str, Any]], bool]:
        self.start()
        norm_imp = "\n".join(sorted(ln.strip() for ln in (imports or "").splitlines() if ln.strip()))
        slot_key = hashlib.sha1(norm_imp.encode("utf-8")).hexdigest()[:12]
        with self._state_lock:
            existing = self._docs.get(slot_key)
        if existing is not None:
            uri, prev_ver, prev_text = existing
            with self._state_lock:
                self._docs.move_to_end(slot_key)
            if prev_text == source:
                with self._state_lock:
                    cached_diags = list(self._diags.get((uri, prev_ver)) or [])
                return uri, prev_ver, cached_diags, True
            new_ver = prev_ver + 1
            self._send_raw({
                "jsonrpc": "2.0", "method": "textDocument/didChange",
                "params": {"textDocument": {"uri": uri, "version": new_ver}, "contentChanges": [{"text": source}]},
            })
            lsp_warm = True
        else:
            evicted = None
            need_recycle = False
            with self._state_lock:
                if len(self._docs) >= MAX_VIRTUAL_DOCS:
                    _, evicted = self._docs.popitem(last=False)
                    self._evictions += 1
                    need_recycle = self._evictions >= 3
            if need_recycle:
                self.stop()
                self.start()
            elif evicted is not None:
                try:
                    self._send_raw({"jsonrpc": "2.0", "method": "textDocument/didClose", "params": {"textDocument": {"uri": evicted[0]}}})
                except Exception:
                    pass
            uri, new_ver, lsp_warm = self._uri_for_key(slot_key), 1, False
            self._send_raw({
                "jsonrpc": "2.0", "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": uri, "languageId": "lean4", "version": new_ver, "text": source}},
            })
        self._request("textDocument/waitForDiagnostics", {"uri": uri, "version": new_ver}, timeout)
        with self._state_lock:
            self._docs[slot_key] = (uri, new_ver, source)
            diags = list(self._diags.get((uri, new_ver)) or [])
        return uri, new_ver, diags, lsp_warm

    def plain_goal(self, uri: str, line0: int, char0: int, timeout: float = 5.0) -> dict[str, Any] | None:
        return self._request("$/lean/plainGoal", {"textDocument": {"uri": uri}, "position": {"line": max(0, int(line0)), "character": max(0, int(char0))}}, timeout)

    def hover(self, uri: str, line0: int, char0: int, timeout: float = 5.0) -> dict[str, Any] | None:
        return self._request("textDocument/hover", {"textDocument": {"uri": uri}, "position": {"line": max(0, int(line0)), "character": max(0, int(char0))}}, timeout)


_OP_LOCKS: dict[str, threading.RLock] = {}


def _get_client_and_lock(workspace: Path | None) -> tuple[LeanLSPClient, threading.RLock]:
    key = str(workspace.resolve()) if workspace is not None else "__init__"
    with _POOL_LOCK:
        client = _LSP_CLIENTS.get(key)
        lock = _OP_LOCKS.get(key)
        if client is None:
            client = LeanLSPClient(workspace)
            _LSP_CLIENTS[key] = client
        if lock is None:
            lock = threading.RLock()
            _OP_LOCKS[key] = lock
        return client, lock


def shutdown_all_lean_lsp() -> None:
    with _POOL_LOCK:
        clients = list(_LSP_CLIENTS.values())
        _LSP_CLIENTS.clear()
    for client in clients:
        client.stop()


atexit.register(shutdown_all_lean_lsp)


def lsp_status_snapshot() -> dict[str, Any]:
    with _POOL_LOCK:
        running = sum(1 for c in _LSP_CLIENTS.values() if c.is_running())
        slots = sum(len(c._docs) for c in _LSP_CLIENTS.values())
    return {"lsp_enabled": lsp_enabled(), "lsp_running": running > 0, "lsp_processes": running, "lsp_cached_slots": slots}


def lsp_has_warm_slot(workspace: Path | None, imports: str) -> bool:
    if not lsp_enabled():
        return False
    key = str(workspace.resolve()) if workspace is not None else "__init__"
    norm_imp = "\n".join(sorted(ln.strip() for ln in (imports or "").splitlines() if ln.strip()))
    slot_key = hashlib.sha1(norm_imp.encode("utf-8")).hexdigest()[:12]
    with _POOL_LOCK:
        client = _LSP_CLIENTS.get(key)
    if client is None or not client.is_running():
        return False
    with client._state_lock:
        return slot_key in client._docs


def lsp_check_document(source: str, imports: str, workspace: Path | None, timeout_seconds: float = 25.0) -> dict[str, Any]:
    """Run full diagnostics check via warm LSP and return CLI-compatible output plus URI."""
    client, lock = _get_client_and_lock(workspace)
    with lock:
        uri, _ver, diags, warm = client.sync_document(source, imports, timeout=timeout_seconds)
    lines = [_format_diag_line(uri, d) for d in diags]
    has_error = any((d.get("severity") or 1) == 1 for d in diags)
    return {"returncode": 1 if has_error else 0, "output": "\n".join(lines), "diagnostics": diags, "uri": uri, "lsp_warm": warm}


def lsp_plain_goal_at(workspace: Path | None, uri: str, line0: int, char0: int, timeout: float = 5.0) -> dict[str, Any] | None:
    client, lock = _get_client_and_lock(workspace)
    with lock:
        if not client.is_running():
            return None
        return client.plain_goal(uri, line0, char0, timeout=timeout)


def _prepare_lsp_doc(formal_statement: str, proof_body: str, imports: str, theorem_name: str | None) -> tuple[str, str, int, list[str], Path | None]:
    from app.ai.lean_check import _check_lean_workspace, _FORBIDDEN_LEAN_PATTERNS, _strip_lean_comments, _validate_imports, validate_locked_signature
    import re as _re
    header, thm = validate_locked_signature(formal_statement, theorem_name=theorem_name, imports=imports)
    imp_viol = _validate_imports(imports)
    if imp_viol:
        raise ValueError("；".join(imp_viol))
    if proof_body.strip():
        stripped = _strip_lean_comments(proof_body)
        for pat, msg in _FORBIDDEN_LEAN_PATTERNS:
            if "sorry" in pat or "admit" in pat:
                continue
            if _re.search(pat, stripped):
                raise ValueError(msg)
    avail, _cmd, cwd, reason = _check_lean_workspace(imports)
    if not avail:
        raise LeanLSPError(reason or "lean_unavailable")
    imp_lines = [ln.strip() for ln in (imports or "").splitlines() if ln.strip()]
    header_parts = [*imp_lines, *([""] if imp_lines else []), header]
    raw_lines = proof_body.splitlines() or ["  "]
    body_lines = [(f"  {ln}" if ln.strip() else "  ") for ln in raw_lines]
    assembled = "\n".join([*header_parts, *body_lines, ""])
    return assembled, thm, len(header_parts), raw_lines, (Path(cwd) if cwd else None)


def lsp_query_goal(formal_statement: str, proof_body: str, line: int, column: int = 0, *, imports: str = "", theorem_name: str | None = None, timeout_seconds: float = 20.0) -> dict[str, Any]:
    from app.ai.lean_check import _suggest_tactics_for_goal, parse_goal_state_block
    t0 = time.perf_counter()
    if not lsp_enabled():
        return {"status": "unavailable", "reason": "lsp_disabled", "goals": [], "primary_goal": None, "suggested_tactics": [], "diagnostics_on_line": []}
    assembled, thm, h_count, body_lines, ws = _prepare_lsp_doc(formal_statement, proof_body, imports, theorem_name)
    target_line0 = h_count + max(0, min(len(body_lines) - 1, int(line) - 1))
    char0 = max(0, int(column)) + 2
    client, lock = _get_client_and_lock(ws)
    with lock:
        uri, _ver, diags, warm = client.sync_document(assembled, imports, timeout=timeout_seconds)
        raw_goal = client.plain_goal(uri, target_line0, char0, timeout=5.0)
    raw_goals = list((raw_goal or {}).get("goals") or [])
    parsed_goals = [g for g in (parse_goal_state_block(txt) for txt in raw_goals) if g]
    primary = parsed_goals[0] if parsed_goals else None
    diag_on_line = [str(d.get("message") or "").strip()[:400] for d in diags if int(((d.get("range") or {}).get("start") or {}).get("line", -1)) == target_line0]
    return {"status": "ok", "theorem_name": thm, "line": int(line), "goals": parsed_goals, "raw_goals": raw_goals, "primary_goal": primary, "suggested_tactics": _suggest_tactics_for_goal(primary["target"], imports=imports) if primary else [], "diagnostics_on_line": diag_on_line, "lsp_warm": warm, "duration_seconds": round(time.perf_counter() - t0, 3)}


def lsp_query_hover(formal_statement: str, proof_body: str, line: int, column: int = 0, *, imports: str = "", theorem_name: str | None = None, timeout_seconds: float = 20.0) -> dict[str, Any]:
    t0 = time.perf_counter()
    if not lsp_enabled():
        return {"status": "unavailable", "reason": "lsp_disabled", "contents": ""}
    assembled, thm, h_count, body_lines, ws = _prepare_lsp_doc(formal_statement, proof_body, imports, theorem_name)
    target_line0 = h_count + max(0, min(len(body_lines) - 1, int(line) - 1))
    client, lock = _get_client_and_lock(ws)
    with lock:
        uri, _ver, _diags, warm = client.sync_document(assembled, imports, timeout=timeout_seconds)
        hov = client.hover(uri, target_line0, max(0, int(column)) + 2, timeout=5.0)
    contents = (hov or {}).get("contents")
    text = contents.get("value", "") if isinstance(contents, dict) else (str(contents) if contents else "")
    return {"status": "ok", "theorem_name": thm, "contents": text[:2000], "range": (hov or {}).get("range"), "lsp_warm": warm, "duration_seconds": round(time.perf_counter() - t0, 3)}
