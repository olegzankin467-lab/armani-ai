"""Санитайзер текста нейросетей: LaTeX → юникод, слэш-артефакты, маркеры.
Общий для чата (handlers) и мини-апа (webapp)."""
import re


def _collapse_slash_artifacts(text: str) -> str:
    """Модели размечают стихи интонационными палками « / » (слово / слово / слово).
    Убираем на строках, где палок ≥2: «Живет / В моей / Душе» → «Живет, В моей, Душе».
    Одиночные « / » и бесспровые (24/7, и/или, (a)/(b)) не трогаем."""
    out_lines = []
    for ln in text.split("\n"):
        n = len(re.findall(r"(?<=\S) / (?=\S)", ln))
        if n >= 2:
            ln = re.sub(r"(?<=\S) / (?=\S)", ", ", ln)
            ln = re.sub(r",\s*(,\s*)+", ", ", ln)  # «С тобой, /» → не оставлять «,,»
        out_lines.append(ln)
    return "\n".join(out_lines)

_SUP = str.maketrans("0123456789+-=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿ")
_SUB = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")
_MATH_WORDS = {
    "times": "×", "cdot": "·", "div": "÷", "pm": "±", "mp": "∓",
    "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "ne": "≠",
    "approx": "≈", "equiv": "≡", "infty": "∞", "sum": "∑", "prod": "∏",
    "partial": "∂", "to": "→", "rightarrow": "→", "leftarrow": "←",
    "Rightarrow": "⇒", "in": "∈", "notin": "∉", "subset": "⊂", "cup": "∪",
    "cap": "∩", "circ": "∘", "degree": "°", "prime": "′", "ldots": "…",
    "cdots": "⋯", "dots": "…", "angle": "∠", "perp": "⊥", "parallel": "∥",
    "int": "∫", "sqrt": "√",
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "kappa": "κ", "lambda": "λ",
    "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ",
    "tau": "τ", "phi": "φ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ",
    "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}


def _math_inner(m: str) -> str:
    """LaTeX-формула → читаемый юникод: \\frac{a}{b}→(a)/(b), a^2→a², \\pi→π…"""
    m = re.sub(r"\\left|\\right", "", m)
    m = re.sub(r"\\sqrt\{([^{}]{1,60})\}", r"√(\1)", m)
    m = re.sub(r"\\frac\{([^{}]{1,60})\}\{([^{}]{1,60})\}", r"(\1)/(\2)", m)
    m = re.sub(r"\\(?:text|mathrm|mathbf|mathbb|mathit|operatorname)\{([^{}]{1,80})\}", r"\1", m)

    def _cmd(mm):
        w = mm.group(1)
        return _MATH_WORDS.get(w, " ")

    m = re.sub(r"\\([A-Za-z]+)", _cmd, m)
    m = re.sub(r"\\[,;! ]", " ", m)
    m = re.sub(r"\\\\", "\n", m)
    m = re.sub(r"\^\{([^{}]{1,12})\}", lambda mm: mm.group(1).translate(_SUP), m)
    m = re.sub(r"\^(\d|n)", lambda mm: mm.group(1).translate(_SUP), m)
    m = re.sub(r"_\{([^{}]{1,12})\}", lambda mm: mm.group(1).translate(_SUB), m)
    m = re.sub(r"_(\d)", lambda mm: mm.group(1).translate(_SUB), m)
    return m.replace("{", "").replace("}", "").strip()


def _math_to_unicode(text: str) -> str:
    """Убирает LaTeX и артефакты моделей ($$, /, *) из ответа."""
    text = re.sub(r"\$\$(.+?)\$\$", lambda m: _math_inner(m.group(1)), text, flags=re.S)
    text = re.sub(r"\\\[(.+?)\\\]", lambda m: _math_inner(m.group(1)), text, flags=re.S)
    text = re.sub(r"\\\((.+?)\\\)", lambda m: _math_inner(m.group(1)), text)
    # $формула$ — содержимое без пробела в начале, не валюта
    text = re.sub(r"\$([^\s$][^$\n]{0,118}?)\$", lambda m: _math_inner(m.group(1)), text)
    # голый LaTeX без делимитеров (модель забыла $…$) — команды однозначны, конвертим
    # порядок: изнутри наружу (сначала sqrt, потом frac), иначе вложенные {} не матчатся
    text = re.sub(r"\\sqrt\{([^{}]{1,60})\}", r"√(\1)", text)
    text = re.sub(r"\\frac\{([^{}]{1,60})\}\{([^{}]{1,60})\}", r"(\1)/(\2)", text)
    text = re.sub(r"(?<=[A-Za-zА-Яа-я0-9\)])\^\{([^{}]{1,12})\}",
                  lambda mm: mm.group(1).translate(_SUP), text)
    text = re.sub(r"(?<=[A-Za-zА-Яа-я0-9\)])\^(\d)",
                  lambda mm: mm.group(1).translate(_SUP), text)
    text = re.sub(r"(?<=[A-Za-zА-Яа-я0-9])_(\d)",
                  lambda mm: mm.group(1).translate(_SUB), text)
    # маркеры списков * → •
    text = re.sub(r"(?m)^\s*\*\s+", "• ", text)
    text = _collapse_slash_artifacts(text)
    return text


