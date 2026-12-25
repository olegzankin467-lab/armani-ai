"""Санитайзер текста нейросетей: LaTeX → юникод, слэш-артефакты, маркеры.
Общий для чата (handlers) и мини-апа (webapp)."""
import re
import html as _html_mod

html_escape = _html_mod.escape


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
    "Rightarrow": "⇒", "Longrightarrow": "⇒", "Longrightarrow": "⇒",
    "longrightarrow": "→", "longleftarrow": "←", "leftrightarrow": "↔",
    "longleftrightarrow": "↔", "Leftrightarrow": "⇔", "Longleftrightarrow": "⇔",
    "uparrow": "↑", "downarrow": "↓", "Uparrow": "⇑", "Downarrow": "⇓",
    "rightleftharpoons": "⇌", "leftrightharpoons": "⇌", "longrightleftharpoons": "⇌",
    "Rrightarrow": "⇉", "in": "∈", "notin": "∉", "subset": "⊂", "cup": "∪",
    "cap": "∩", "circ": "∘", "degree": "°", "prime": "′", "ldots": "…",
    "cdots": "⋯", "dots": "…", "angle": "∠", "perp": "⊥", "parallel": "∥",
    "int": "∫", "sqrt": "√",
    "sin": "sin", "cos": "cos", "tan": "tan", "cot": "cot", "sec": "sec", "csc": "csc",
    "log": "log", "ln": "ln", "lg": "lg", "exp": "exp", "lim": "lim", "max": "max", "min": "min",
    "left": "", "right": "", "displaystyle": "", "limits": "", "quad": " ", "qquad": "  ",
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "kappa": "κ", "lambda": "λ",
    "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ",
    "tau": "τ", "phi": "φ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ",
    "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}


def _math_inner(m: str) -> str:
    """LaTeX-формула → читаемый юникод: \\frac{a}{b}→(a)/(b), a^2→a², \\pi→π…"""
    m = _unwrap_text_cmds(m)
    m = m.replace("{,}", ",")  # LaTeX-десятичная запятая: \frac{120}{0{,}35}
    m = re.sub(r"\\sqrt\{([^{}]{1,60})\}", r"√(\1)", m)
    m = re.sub(r"\\frac\{([^{}]{1,60})\}\{([^{}]{1,60})\}", r"(\1)/(\2)", m)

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
    # код не трогаем (в нём \n, \frac и прочие бэкслеши легитимны)
    _codes: list = []

    def _cst(mm):
        _codes.append(mm.group(0))
        return chr(2) + str(len(_codes) - 1) + chr(2)

    text = re.sub(r"```.*?```", _cst, text, flags=re.S)
    text = re.sub(r"`[^`\n]+`", _cst, text)
    text = re.sub(r"\$\$(.+?)\$\$", lambda m: _math_inner(m.group(1)), text, flags=re.S)
    text = re.sub(r"\\\[(.+?)\\\]", lambda m: _math_inner(m.group(1)), text, flags=re.S)
    text = re.sub(r"\\\((.+?)\\\)", lambda m: _math_inner(m.group(1)), text)
    # $формула$ — содержимое без пробела в начале, не валюта
    text = re.sub(r"\$([^\s$][^$\n]{0,118}?)\$", lambda m: _math_inner(m.group(1)), text)
    # голый LaTeX без делимитеров (модель забыла $…$) — команды однозначны, конвертим
    # порядок: изнутри наружу (сначала sqrt, потом frac), иначе вложенные {} не матчатся
    text = _unwrap_text_cmds(text)
    text = text.replace("{,}", ",")
    text = re.sub(r"\\sqrt\{([^{}]{1,60})\}", r"√(\1)", text)
    text = re.sub(r"\\frac\{([^{}]{1,60})\}\{([^{}]{1,60})\}", r"(\1)/(\2)", text)
    text = re.sub(r"\^\{([^{}]{1,12})\}", lambda mm: mm.group(1).translate(_SUP), text)
    text = re.sub(r"_\{([^{}]{1,12})\}", lambda mm: mm.group(1).translate(_SUB), text)
    text = re.sub(r"(?<=[A-Za-zА-Яа-я0-9\)])\^(\d)",
                  lambda mm: mm.group(1).translate(_SUP), text)
    text = re.sub(r"(?<=[A-Za-zА-Яа-я0-9\)])_(\d)",
                  lambda mm: mm.group(1).translate(_SUB), text)
    # голые команды LaTeX вне формул: \sin → sin, \gamma → γ, \left → ничего
    text = re.sub(r"\\([A-Za-z]+)", lambda mm: _MATH_WORDS.get(mm.group(1), mm.group(1)), text)
    text = re.sub(r"\\[,;! ]", " ", text)
    # escaped-пунктуация: 100\% → 100%, \& → &, \_ → _ (после $-конвертации — безопасно)
    text = re.sub(r"\\([%&#_{}$])", r"\1", text)
    text = re.sub(chr(2) + r"(\d+)" + chr(2), lambda m: _codes[int(m.group(1))], text)
    # маркеры списков * → •
    text = re.sub(r"(?m)^\s*\*\s+", "• ", text)
    text = _collapse_slash_artifacts(text)
    return text




# ---------------------------------------------------------------- дроби
# Числитель над горизонтальной чертой, знаменатель под ней.
# Чат: моноширинный блок. Мини-ап: настоящая CSS-дробь.

BS = chr(92)  # бэкслеш без эскейпинга
_FRAC_NEEDLE = BS + 'frac{'


def _match_brace(text: str, open_idx: int) -> int:
    depth = 0
    for i in range(open_idx, len(text)):
        if text[i] == '{':
            depth += 1
        elif text[i] == '}':
            depth -= 1
            if depth == 0:
                return i
    return -1


def _frac_art(num: str, den: str) -> str:
    num, den = num.strip(), den.strip()
    w = max(len(num), len(den), 3)
    bar = chr(0x2500) * (w + 2)
    return num.center(w) + chr(10) + bar + chr(10) + den.center(w)


_VULGAR = {
    ("1", "2"): "½", ("1", "3"): "⅓", ("2", "3"): "⅔", ("1", "4"): "¼",
    ("3", "4"): "¾", ("1", "5"): "⅕", ("2", "5"): "⅖", ("3", "5"): "⅗",
    ("4", "5"): "⅘", ("1", "6"): "⅙", ("5", "6"): "⅚", ("1", "8"): "⅛",
    ("3", "8"): "⅜", ("5", "8"): "⅝", ("7", "8"): "⅞",
}
_TEXT_CMDS = ("text", "mathrm", "mathbf", "mathbb", "mathit", "bm", "boldsymbol", "operatorname", "ce")
_BS = chr(92)


def _unwrap_text_cmds(text: str) -> str:
    r"""Разворачивает \text{...}, \mathrm{...}, \ce{...} (в т.ч. вложенные скобки:
    \ce{Cu^{2+}} → Cu^{2+}, дальше степени обработает sup/sub-проход)."""
    for _ in range(6):
        best = None
        for w in _TEXT_CMDS:
            needle = _BS + w + "{"
            j = text.find(needle)
            if j >= 0 and (best is None or j < best[0]):
                best = (j, needle)
        if best is None:
            return text
        j, needle = best
        k = _match_brace(text, j + len(needle) - 1)
        if k < 0:
            return text  # незакрытая скобка — не трогаем, пусть live-текст ждёт хвост
        text = text[:j] + text[j + len(needle):k] + text[k + 1:]
    return text


_INT_RE = re.compile(r"^\d{1,3}$")
_FRAC_SLASH = chr(0x2044)


def _frac_inline(num: str, den: str) -> str:
    """Дробь одной строкой: 1/2→½, 12/5→¹²⁄₅, a×h/2→(a × h)⁄2."""
    num, den = num.strip(), den.strip()
    if _INT_RE.match(num) and _INT_RE.match(den):
        v = _VULGAR.get((num, den))
        if v:
            return v
        return num.translate(_SUP) + _FRAC_SLASH + den.translate(_SUB)

    def _wrap(x: str) -> str:
        return "(" + x + ")" if re.search(r"[+\-×÷·^\s]", x) else x

    return _wrap(num) + _FRAC_SLASH + _wrap(den)


def _frac_render(num: str, den: str, mode: str, depth: int, tokens: list) -> str:
    num_f = _math_inner(num)
    den_f = _math_inner(den)
    if mode == 'web':
        tokens.append(
            "<span class='frac'><span class='fn'>" + html_escape(num_f)
            + "</span><span class='fd'>" + html_escape(den_f) + "</span></span>"
        )
        return chr(3) + str(len(tokens) - 1) + chr(3)
    # Telegram: инлайн-дробь одной строкой (блоки-«код» с </> разваливали ответ)
    return _frac_inline(num_f, den_f)


def _convert_fractions(text: str, mode: str, depth: int, tokens: list) -> str:
    out: list[str] = []
    i = 0
    while True:
        j = text.find(_FRAC_NEEDLE, i)
        if j < 0:
            out.append(text[i:])
            break
        c1 = _match_brace(text, j + 5)  # игла 'frac{' уже содержит открывающую {
        if c1 < 0 or c1 + 1 >= len(text) or text[c1 + 1] != '{':
            out.append(text[i : j + 6])
            i = j + 6
            continue
        c2 = _match_brace(text, c1 + 1)
        if c2 < 0:
            out.append(text[i : j + 6])
            i = j + 6
            continue
        out.append(text[i:j])
        out.append(_frac_render(text[j + 6 : c1], text[c1 + 2 : c2], mode, depth, tokens))
        i = c2 + 1
    return ''.join(out)


def fractions_stash(text: str, mode: str) -> tuple[str, list]:
    tokens: list = []
    # код не конвертим: ```…``` и `…` прячем на время работы с дробями
    _codes: list = []

    def _cst(mm):
        _codes.append(mm.group(0))
        return chr(2) + str(len(_codes) - 1) + chr(2)

    text = re.sub(r"```.*?```", _cst, text, flags=re.S)
    text = re.sub(r"`[^`\n]+`", _cst, text)
    converted = _convert_fractions(text, mode, 0, tokens)
    converted = re.sub(chr(2) + r"(\d+)" + chr(2), lambda m: _codes[int(m.group(1))], converted)
    return converted, tokens
