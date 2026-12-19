"""Deterministic, reversible OCR garble & math symbol cleanup for extracted textbook chunks."""
from __future__ import annotations

import re
from typing import Literal

_LIGATURES = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "ft",
    "\ufb06": "st",
}

# Common Private-Use Area (Symbol font / PDF encoding) mojibake seen in math PDFs.
_PUA_MATH_MAP = {
    "\uf0b4": "×",
    "\uf0b1": "±",
    "\uf0a3": "≤",
    "\uf0b3": "≥",
    "\uf0b9": "≠",
    "\uf0ce": "∈",
    "\uf0cf": "∉",
    "\uf0cc": "⊂",
    "\uf0cd": "⊆",
    "\uf022": "∀",
    "\uf024": "∃",
    "\uf0a5": "∞",
    "\uf0de": "⇒",
    "\uf0ae": "→",
    "\uf0e5": "∑",
    "\uf0f2": "∫",
    "\uf0d6": "√",
    "\uf061": "α",
    "\uf062": "β",
    "\uf064": "δ",
    "\uf065": "ε",
    "\uf06c": "λ",
    "\uf06d": "μ",
    "\uf070": "π",
    "\uf073": "σ",
    "\uf077": "ω",
}

_FULLWIDTH_MATH = str.maketrans({
    "０": "0", "１": "1", "２": "2", "３": "3", "４": "4",
    "５": "5", "６": "6", "７": "7", "８": "8", "９": "9",
    "＋": "+", "－": "-", "＝": "=", "＜": "<", "＞": ">", "／": "/",
})

_ASCII_TO_UNICODE_MATH = [
    (re.compile(r"<=>"), "⇔"),
    (re.compile(r"=>"), "⇒"),
    (re.compile(r"->"), "→"),
    (re.compile(r"<="), "≤"),
    (re.compile(r">="), "≥"),
    (re.compile(r"!="), "≠"),
    (re.compile(r"\+-"), "±"),
]

_UNICODE_TO_LATEX = {
    "≤": r"\le ",
    "≥": r"\ge ",
    "≠": r"\neq ",
    "∈": r"\in ",
    "∉": r"\notin ",
    "⊂": r"\subset ",
    "⊆": r"\subseteq ",
    "∀": r"\forall ",
    "∃": r"\exists ",
    "∞": r"\infty ",
    "→": r"\to ",
    "⇒": r"\Rightarrow ",
    "⇔": r"\Leftrightarrow ",
    "±": r"\pm ",
    "×": r"\times ",
    "∑": r"\sum ",
    "∫": r"\int ",
    "√": r"\sqrt ",
    "α": r"\alpha ",
    "β": r"\beta ",
    "γ": r"\gamma ",
    "δ": r"\delta ",
    "ε": r"\varepsilon ",
    "θ": r"\theta ",
    "λ": r"\lambda ",
    "μ": r"\mu ",
    "π": r"\pi ",
    "σ": r"\sigma ",
    "φ": r"\varphi ",
    "ω": r"\omega ",
    "Δ": r"\Delta ",
    "Σ": r"\Sigma ",
    "Ω": r"\Omega ",
}

_RULE_LABELS = {
    "control_chars": "清理控制/零宽字符",
    "ligatures": "修复连字编码",
    "pua_symbols": "修复私用区数学乱码",
    "hyphen_wraps": "合并连字符断行",
    "cjk_spaces": "合并中文间断空格",
    "fullwidth_math": "规范全角数字与运算符",
    "math_symbols": "规范数学关系符号",
    "latex_symbols": "转换为 LaTeX 数学符号",
    "whitespace": "整理多余空行与行尾空格",
}


def clean_textbook_ocr(text: str, mode: Literal["unicode", "latex"] = "unicode") -> dict:
    """Apply deterministic OCR cleanup rules and report exact per-rule fix counts."""
    original = str(text or "")
    out = original.replace("\r\n", "\n").replace("\r", "\n")
    counts: dict[str, int] = {}

    # 1. Remove invisible PDF control chars, soft hyphens, zero-width spaces, NBSP -> space
    out, c1 = re.subn(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u00ad\u200b-\u200d\ufeff]", "", out)
    out, c1b = re.subn(r"\u00a0", " ", out)
    if c1 + c1b:
        counts["control_chars"] = c1 + c1b

    # 2. Repair PDF ligatures (ﬁ, ﬂ, ﬀ, ﬃ, ﬄ)
    lig_fixes = 0
    for src, dst in _LIGATURES.items():
        if src in out:
            lig_fixes += out.count(src)
            out = out.replace(src, dst)
    if lig_fixes:
        counts["ligatures"] = lig_fixes

    # 3. Repair Private-Use Area math font mojibake
    pua_fixes = 0
    for src, dst in _PUA_MATH_MAP.items():
        if src in out:
            pua_fixes += out.count(src)
            out = out.replace(src, dst)
    if pua_fixes:
        counts["pua_symbols"] = pua_fixes

    # 4. Rejoin hyphenated English words across line breaks (e.g., con-\ntinuous -> continuous)
    out, c4 = re.subn(r"([A-Za-z]{2,})-[ \t]*\n[ \t]*([a-z]{2,})", r"\1\2", out)
    if c4:
        counts["hyphen_wraps"] = c4

    # 5. Collapse spurious single spaces inserted between CJK characters by PDF extractors
    out, c5 = re.subn(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])", "", out)
    if c5:
        counts["cjk_spaces"] = c5

    # 6. Normalize fullwidth digits & math operators (preserve Chinese prose punctuation)
    translated = out.translate(_FULLWIDTH_MATH)
    if translated != out:
        fw_count = sum(1 for a, b in zip(out, translated) if a != b)
        counts["fullwidth_math"] = fw_count
        out = translated

    # 7. Normalize ASCII math shorthands (<=, >=, !=, ->, =>, <=>, +-)
    sym_fixes = 0
    for pattern, repl in _ASCII_TO_UNICODE_MATH:
        out, n = pattern.subn(repl, out)
        sym_fixes += n
    if sym_fixes:
        counts["math_symbols"] = sym_fixes

    # 8. Optional conversion of Unicode math symbols to LaTeX macros
    if mode == "latex":
        latex_fixes = 0
        for src, dst in _UNICODE_TO_LATEX.items():
            if src in out:
                latex_fixes += out.count(src)
                out = out.replace(src, dst)
        # Clean up double spaces created after macros before punctuation/spaces
        out = re.sub(r"(\\[A-Za-z]+) +(?=[\s,.;:)\]}，。；：）])", r"\1", out)
        if latex_fixes:
            counts["latex_symbols"] = latex_fixes

    # 9. Trailing spaces & excessive blank lines
    before_ws = out
    out, c9a = re.subn(r"[ \t]+\n", "\n", out)
    out, c9b = re.subn(r"\n{3,}", "\n\n", out)
    out = out.strip()
    if out != before_ws:
        counts["whitespace"] = max(1, c9a + c9b)

    total_fixes = sum(counts.values())
    changed = out != original
    summary_parts = [f"{_RULE_LABELS.get(k, k)} {v} 处" for k, v in counts.items()]
    summary = "；".join(summary_parts) if summary_parts else "未发现常见 OCR 乱码或格式问题"
    return {
        "cleaned": out,
        "changed": changed,
        "mode": mode,
        "total_fixes": total_fixes,
        "counts": counts,
        "summary": summary,
    }
