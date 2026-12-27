"""Zero-.env local vision and OCR engines for PDF crop assistance.

Priority fallback when no remote vision API key is configured:
1. Auto-discovered local Ollama vision model (if running on localhost:11434)
2. Local LaTeX formula OCR (rapid-latex-ocr ONNX) + macOS Apple Vision OCR (Swift)
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


_OLLAMA_VISION_PATTERNS = (
    "qwen2.5vl",
    "qwen2-vl",
    "qwen3-vl",
    "llava",
    "minicpm-v",
    "llama3.2-vision",
    "gemma3",
    "moondream",
    "internvl",
    "pixtral",
    "bakllava",
)

_OLLAMA_CACHE_LOCK = threading.Lock()
_OLLAMA_CACHE: dict[str, Any] = {"at": 0.0, "host": "", "model": None}
_OLLAMA_CACHE_TTL = 30.0

_OCR_INIT_LOCK = threading.Lock()
_LATEX_OCR_ENGINE = None
_LATEX_OCR_FAILED = False

_SWIFT_BIN_LOCK = threading.Lock()
_SWIFT_OCR_BIN = Path(tempfile.gettempdir()) / "math-agent-apple-ocr-v2"

_SWIFT_OCR_SOURCE = r"""
import Foundation
import Vision
import AppKit

guard CommandLine.arguments.count > 1 else { exit(2) }
let path = CommandLine.arguments[1]
guard let img = NSImage(contentsOfFile: path),
      let tiff = img.tiffRepresentation,
      let rep = NSBitmapImageRep(data: tiff),
      let cgImg = rep.cgImage else {
    exit(3)
}

let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.usesLanguageCorrection = true
request.recognitionLanguages = ["zh-Hans", "en-US"]

let handler = VNImageRequestHandler(cgImage: cgImg, options: [:])
do {
    try handler.perform([request])
} catch {
    exit(4)
}

guard let obs = request.results else {
    print("[]")
    exit(0)
}
let sorted = obs.sorted { a, b in
    let dy = abs(a.boundingBox.midY - b.boundingBox.midY)
    if dy > 0.015 { return a.boundingBox.midY > b.boundingBox.midY }
    return a.boundingBox.minX < b.boundingBox.minX
}
var rows: [[String: Any]] = []
for item in sorted {
    if let top = item.topCandidates(1).first {
        let bb = item.boundingBox
        rows.append([
            "text": top.string,
            "x": bb.origin.x,
            "y": 1.0 - bb.origin.y - bb.size.height,
            "w": bb.size.width,
            "h": bb.size.height
        ])
    }
}
if let jsonData = try? JSONSerialization.data(withJSONObject: rows, options: []),
   let jsonStr = String(data: jsonData, encoding: .utf8) {
    print(jsonStr)
} else {
    print("[]")
}
"""


def _ollama_host() -> str:
    return (os.getenv("OLLAMA_HOST") or "http://127.0.0.1:11434").rstrip("/")


def detect_ollama_vision_model(*, force_refresh: bool = False) -> str | None:
    """Auto-discover a running local Ollama vision model without requiring .env config."""
    host = _ollama_host()
    now = time.monotonic()
    with _OLLAMA_CACHE_LOCK:
        if not force_refresh and _OLLAMA_CACHE["host"] == host and (now - _OLLAMA_CACHE["at"]) < _OLLAMA_CACHE_TTL:
            return _OLLAMA_CACHE["model"]

    model_found: str | None = None
    try:
        req = urllib.request.Request(f"{host}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=0.4) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
        models = payload.get("models") or []
        names = [str(m.get("name") or "") for m in models if isinstance(m, dict)]
        for name in names:
            low = name.lower()
            if any(pat in low for pat in _OLLAMA_VISION_PATTERNS):
                model_found = name
                break
    except Exception:
        model_found = None

    with _OLLAMA_CACHE_LOCK:
        _OLLAMA_CACHE["at"] = now
        _OLLAMA_CACHE["host"] = host
        _OLLAMA_CACHE["model"] = model_found
    return model_found


def call_ollama_vision(
    image_b64: str,
    system_prompt: str,
    user_prompt: str,
    *,
    model: str | None = None,
    timeout: float = 45.0,
) -> tuple[str, str]:
    """Call a local Ollama vision model via /api/chat and return (content, model_name)."""
    target_model = model or detect_ollama_vision_model()
    if not target_model:
        raise RuntimeError("未检测到运行中的本地 Ollama 视觉模型。")
    host = _ollama_host()
    body = json.dumps({
        "model": target_model,
        "stream": False,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt, "images": [image_b64]},
        ],
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{host}/api/chat",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = str(((data.get("message") or {}).get("content")) or "").strip()
    if not content:
        raise RuntimeError("Ollama 视觉模型返回了空内容。")
    return content, target_model


def macos_vision_available() -> bool:
    return platform.system() == "Darwin" and (shutil.which("swiftc") is not None or shutil.which("swift") is not None)


def _ensure_swift_ocr_binary() -> Path | None:
    if not macos_vision_available():
        return None
    if shutil.which("swiftc") is None:
        return None
    with _SWIFT_BIN_LOCK:
        if _SWIFT_OCR_BIN.is_file() and os.access(_SWIFT_OCR_BIN, os.X_OK):
            return _SWIFT_OCR_BIN
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".swift", delete=False, encoding="utf-8") as src:
                src.write(_SWIFT_OCR_SOURCE)
                src_path = Path(src.name)
            try:
                completed = subprocess.run(
                    ["/usr/bin/swiftc", "-O", str(src_path), "-o", str(_SWIFT_OCR_BIN)],
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                if completed.returncode == 0 and _SWIFT_OCR_BIN.is_file():
                    return _SWIFT_OCR_BIN
            finally:
                src_path.unlink(missing_ok=True)
        except Exception:
            return None
    return None


def _run_macos_vision_boxes(image_bytes: bytes, timeout: float = 12.0) -> list[dict[str, Any]]:
    if not image_bytes or not macos_vision_available():
        return []
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as img_file:
        img_file.write(image_bytes)
        img_path = Path(img_file.name)
    try:
        binary = _ensure_swift_ocr_binary()
        if binary is not None:
            completed = subprocess.run([str(binary), str(img_path)], capture_output=True, text=True, timeout=timeout)
            raw = (completed.stdout or "").strip() if completed.returncode == 0 else ""
        else:
            swift = shutil.which("swift")
            if not swift:
                return []
            with tempfile.NamedTemporaryFile("w", suffix=".swift", delete=False, encoding="utf-8") as src:
                src.write(_SWIFT_OCR_SOURCE)
                src_path = Path(src.name)
            try:
                completed = subprocess.run([swift, str(src_path), str(img_path)], capture_output=True, text=True, timeout=max(timeout, 15.0))
                raw = (completed.stdout or "").strip() if completed.returncode == 0 else ""
            finally:
                src_path.unlink(missing_ok=True)
        if not raw:
            return []
        parsed = json.loads(raw)
        return [item for item in parsed if isinstance(item, dict) and str(item.get("text") or "").strip()]
    except Exception:
        return []
    finally:
        img_path.unlink(missing_ok=True)


def run_macos_vision_ocr(image_bytes: bytes, timeout: float = 12.0) -> str:
    """Run native macOS Vision text recognition on image bytes (zero install, zero API key)."""
    boxes = _run_macos_vision_boxes(image_bytes, timeout=timeout)
    return "\n".join(str(b["text"]).strip() for b in boxes).strip()


def formula_ocr_available() -> bool:
    return importlib.util.find_spec("rapid_latex_ocr") is not None


def _get_latex_ocr_engine():
    global _LATEX_OCR_ENGINE, _LATEX_OCR_FAILED
    if _LATEX_OCR_FAILED:
        return None
    if _LATEX_OCR_ENGINE is not None:
        return _LATEX_OCR_ENGINE
    with _OCR_INIT_LOCK:
        if _LATEX_OCR_ENGINE is not None:
            return _LATEX_OCR_ENGINE
        if _LATEX_OCR_FAILED:
            return None
        try:
            from rapid_latex_ocr import LaTeXOCR
            _LATEX_OCR_ENGINE = LaTeXOCR()
            return _LATEX_OCR_ENGINE
        except Exception:
            _LATEX_OCR_FAILED = True
            return None


def _clean_latex_ocr_output(tex: str) -> str:
    out = str(tex or "").strip()
    out = re.sub(r"\\boldsymbol\{([^{}]+)\}", r"\1", out)
    out = re.sub(r"\\d\{([^{}]+)\}", r"\1", out)
    out = re.sub(r"\{\s*([A-Za-z])\s*\}", r"\1", out)
    out = re.sub(r"\s{2,}", " ", out)
    return out.strip()


def _tight_crop_png_bytes(image_bytes: bytes, pad: int = 16) -> bytes:
    """Crop excess white margins around ink pixels to improve LaTeX OCR accuracy."""
    try:
        import numpy as np
        from PIL import Image
        with Image.open(io.BytesIO(image_bytes)) as im:
            rgb = im.convert("RGB")
            arr = np.asarray(rgb)
            gray = arr.mean(axis=2)
            ys, xs = np.where(gray < 235)
            if len(ys) == 0 or len(xs) == 0:
                return image_bytes
            top = max(0, int(ys.min()) - pad)
            bottom = min(rgb.height, int(ys.max()) + pad + 1)
            left = max(0, int(xs.min()) - pad)
            right = min(rgb.width, int(xs.max()) + pad + 1)
            cropped = rgb.crop((left, top, right, bottom))
            buf = io.BytesIO()
            cropped.save(buf, format="PNG")
            return buf.getvalue()
    except Exception:
        return image_bytes


def _image_is_tiny(image_bytes: bytes) -> bool:
    try:
        from PIL import Image
        with Image.open(io.BytesIO(image_bytes)) as im:
            return im.width < 8 or im.height < 8
    except Exception:
        return len(image_bytes) < 120


def _count_cjk_chars(text: str) -> int:
    return len(re.findall(r"[\u4e00-\u9fff]", text or ""))


def run_local_formula_ocr(image_bytes: bytes) -> str:
    """Run local ONNX LaTeX formula OCR (rapid-latex-ocr) safely; returns '' if unavailable."""
    if not image_bytes or not formula_ocr_available() or _image_is_tiny(image_bytes):
        return ""
    engine = _get_latex_ocr_engine()
    if engine is None:
        return ""
    try:
        cropped = _tight_crop_png_bytes(image_bytes)
        res = engine(cropped)
        text = res[0] if isinstance(res, tuple) else res
        return _clean_latex_ocr_output(str(text or ""))
    except Exception:
        return ""


def _crop_non_cjk_formula_bands(image_bytes: bytes, boxes: list[dict[str, Any]]) -> list[bytes]:
    """Extract horizontal bands that contain non-CJK math formulas when Vision detects mixed prose."""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(image_bytes)) as im:
            w, h = im.size
            cjk_boxes = [b for b in boxes if _count_cjk_chars(str(b.get("text") or "")) >= 2]
            if not cjk_boxes:
                return []
            # Find y-bands outside CJK text lines that still contain substantial ink
            non_cjk_boxes = [b for b in boxes if _count_cjk_chars(str(b.get("text") or "")) == 0]
            bands: list[bytes] = []
            for b in non_cjk_boxes:
                y0 = max(0, int((float(b["y"]) - 0.02) * h))
                y1 = min(h, int((float(b["y"]) + float(b["h"]) + 0.02) * h))
                x0 = max(0, int((float(b["x"]) - 0.02) * w))
                x1 = min(w, int((float(b["x"]) + float(b["w"]) + 0.02) * w))
                # Ensure this band does not overlap heavily with a CJK line
                mid_y = (y0 + y1) / 2.0
                overlaps_cjk = any((float(cb["y"]) * h) <= mid_y <= ((float(cb["y"]) + float(cb["h"])) * h) for cb in cjk_boxes)
                if overlaps_cjk or (y1 - y0) < 12 or (x1 - x0) < 16:
                    continue
                crop = im.convert("RGB").crop((x0, y0, x1, y1))
                buf = io.BytesIO()
                crop.save(buf, format="PNG")
                bands.append(buf.getvalue())
            return bands[:3]
    except Exception:
        return []


def run_local_ocr_extract(image_bytes: bytes) -> dict[str, Any]:
    """Run local zero-key formula + macOS Vision OCR with smart mixed-line routing."""
    boxes = _run_macos_vision_boxes(image_bytes)
    vision_text = "\n".join(str(b["text"]).strip() for b in boxes).strip()
    cjk_count = _count_cjk_chars(vision_text)
    alpha_words = len(re.findall(r"[A-Za-z]{3,}", vision_text or ""))
    prose_like = cjk_count >= 4 or alpha_words >= 5

    formula = ""
    if prose_like and boxes:
        # Mixed Chinese/English textbook snippet: run LaTeX OCR ONLY on pure math bands!
        cjk_lines = [str(b["text"]).strip() for b in boxes if _count_cjk_chars(str(b.get("text") or "")) >= 2]
        math_bands = _crop_non_cjk_formula_bands(image_bytes, boxes)
        formulas = [f for f in (run_local_formula_ocr(band) for band in math_bands) if f]
        formula = " \\\\\n".join(formulas)
        if formulas:
            vision_text = "\n".join(cjk_lines).strip() or vision_text
    else:
        formula = run_local_formula_ocr(image_bytes)

    if not vision_text and not formula:
        return {
            "empty": True,
            "latex": "",
            "plain_text": "",
            "formula": "",
            "vision_text": "",
            "engine": "none",
            "engines_used": [],
        }

    engines_used: list[str] = []
    if formula:
        engines_used.append("rapid_latex_ocr")
    if vision_text:
        engines_used.append("macos_vision_ocr")

    if formula and not prose_like:
        latex_out = f"\\[\n{formula}\n\\]"
        plain_out = vision_text or formula
        engine_name = "local_formula_ocr"
    elif formula and vision_text:
        latex_out = f"{vision_text}\n\n\\[\n{formula}\n\\]"
        plain_out = vision_text
        engine_name = "local_hybrid_ocr"
    else:
        latex_out = vision_text
        plain_out = vision_text
        engine_name = "macos_vision_ocr"

    return {
        "empty": False,
        "latex": latex_out,
        "plain_text": plain_out,
        "formula": formula,
        "vision_text": vision_text,
        "engine": engine_name,
        "engines_used": engines_used,
    }


def local_vision_capabilities() -> dict[str, Any]:
    ollama_model = detect_ollama_vision_model()
    f_ok = formula_ocr_available()
    v_ok = macos_vision_available()
    return {
        "ollama_vision_available": bool(ollama_model),
        "ollama_vision_model": ollama_model,
        "formula_ocr_available": f_ok,
        "macos_vision_ocr_available": v_ok,
        "zero_config_ocr_ready": bool(f_ok or v_ok or ollama_model),
    }
