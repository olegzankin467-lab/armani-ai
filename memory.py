"""Консервативная долговременная память на основе сообщений самого пользователя.

Функции ниже не вызывают модель и не читают историю чатов. В память попадают
только дословные фрагменты явных утверждений о себе: место жительства/поездки,
учёба, работа, увлечения и похожие сведения. Вопросы, просьбы, планы, факты о
других людях и любые ответы бота в память не извлекаются.
"""

import re


_FIRST_PERSON_RE = re.compile(
    r"(?<![\w])(?:я|мне|меня|мной|мой|моя|моё|мои)(?![\w])"
    r"|(?<![\w])у\s+меня(?![\w])"
    r"|(?<![\w])со\s+мной(?![\w])",
    re.IGNORECASE,
)
_AGE_RE = re.compile(
    r"(?<![\w])мне\s+\d{1,3}(?:\s*(?:лет|года|год))?(?![\w])",
    re.IGNORECASE,
)
_PLACE_RE = re.compile(
    r"(?<![\w])(?:из|в)\s+[\w-]+",
    re.IGNORECASE,
)
_PAST_PLACE_RE = re.compile(
    r"(?<![\w])(?:был|была|были|побывал|побывала)\s+(?:в|из)\s+[\w-]+",
    re.IGNORECASE,
)
_IMPLICIT_SELF_RE = re.compile(
    r"^(?:живу|учусь|учился|училась|работаю|работал|работала|"
    r"увлекаюсь|интересуюсь|занимаюсь|люблю|нравится|"
    r"был|была|побывал|побывала)\b",
    re.IGNORECASE,
)
_SELF_FACT_RE = re.compile(
    r"(?<![\w])(?:"
    r"живу|учусь|учился|училась|работаю|работал|работала|"
    r"увлекаюсь|интересуюсь|занимаюсь|люблю|нравится|"
    r"родился|родилась|"
    r"студент\w*|школьник\w*|ученик\w*|учениц\w*|"
    r"программист\w*|дизайнер\w*|менеджер\w*|бухгалтер\w*|"
    r"врач\w*|учитель\w*|инженер\w*|юрист\w*|музыкант\w*|"
    r"художник\w*|писатель\w*|журналист\w*|повар\w*|водитель\w*|артист\w*|"
    r"школ\w*|университет\w*|колледж\w*|техникум\w*|институт\w*|академия\w*|"
    r"класс\w*|курс\w*|"
    r"професс\w*|работ\w*|учёб\w*|учеб\w*|образован\w*|"
    r"город\w*|стран\w*|регион\w*|"
    r"имя|зовут|собак\w*|кошк\w*|хобби|спорт\w*|музык\w*|"
    r"фильм\w*|книг\w*|игр\w*|программир\w*"
    r")(?![\w])",
    re.IGNORECASE,
)
_NON_FACT_RE = re.compile(
    r"(?<![\w])(?:"
    r"хочу|хотел|хотела|планирую|собираюсь|буду|бы|мог|могла|могли|"
    r"наверное|возможно|кажется|думаю|считаю|"
    r"нарисуй|сгенерируй|создай|покажи|напиши|помоги|объясни|"
    r"реши|найди|переведи|запомни|отвечай|форматируй|пиши"
    r")(?![\w])",
    re.IGNORECASE,
)
_THIRD_PERSON_RE = re.compile(
    r"(?<![\w])(?:он|она|они|друг|подруга|мама|папа|брат|сестра|сын|дочь|"
    r"ребёнок|ребенок)(?![\w])",
    re.IGNORECASE,
)
_QUESTION_START_RE = re.compile(
    r"^(?:как|где|когда|почему|зачем|что|кто|сколько|почём)\b",
    re.IGNORECASE,
)
_ROLE_PREFIX_RE = re.compile(
    r"^(?:бот|ассистент|армани(?:\s+ai)?|юзер|пользователь|user|assistant)\b",
    re.IGNORECASE,
)


def _clauses(text: str):
    """Разбить сообщение на утверждения без изменения их содержания."""
    for part in re.split(r"(?:\r?\n)+|\s*;\s*|(?<=[.!?])\s+", text or ""):
        clause = part.strip().strip("•-*— ").strip()
        clause = re.sub(
            r"^(?:привет(?:ы)?|здравствуй(?:те)?)[,!\s]+",
            "",
            clause,
            flags=re.IGNORECASE,
        ).strip()
        if clause:
            yield clause


def normalize_fact(fact: str) -> str:
    """Ключ для дедупликации, не меняющий сохраняемый оригинальный текст."""
    return re.sub(r"\s+", " ", fact.strip().casefold()).strip(" .;")


def extract_self_facts(text: str) -> list[str]:
    """Вернуть только дословные явные сведения пользователя о себе.

    Это намеренно консервативный фильтр: если нельзя однозначно сказать, что
    фраза является утверждением о себе, она пропускается.
    """
    facts: list[str] = []
    seen: set[str] = set()
    for clause in _clauses(text):
        if not 3 <= len(clause) <= 300:
            continue
        if "?" in clause or _QUESTION_START_RE.match(clause) or _ROLE_PREFIX_RE.match(clause):
            continue
        if _NON_FACT_RE.search(clause) or _THIRD_PERSON_RE.search(clause):
            continue
        if not (_FIRST_PERSON_RE.match(clause) or _IMPLICIT_SELF_RE.match(clause)):
            continue
        if not (
            _SELF_FACT_RE.search(clause)
            or _AGE_RE.search(clause)
            or _PLACE_RE.search(clause)
            or _PAST_PLACE_RE.search(clause)
        ):
            continue
        key = normalize_fact(clause)
        if key and key not in seen:
            seen.add(key)
            facts.append(clause)
        if len(facts) >= 8:
            break
    return facts


def remember_explicit(user_id: int, text: str) -> list[str]:
    """Добавить в память только факты из одного сообщения пользователя.

    Возвращает добавленные фрагменты. Импорт БД отложен, чтобы модуль был
    независимым при тестировании извлечения и не создавал цикл импорта.
    """
    facts = extract_self_facts(text)
    if not facts:
        return []

    import db

    current = db.get_memory(user_id)
    known = {
        normalize_fact(line.strip().lstrip("•- "))
        for line in current.splitlines()
        if line.strip().lstrip("•- ")
    }
    additions: list[str] = []
    for fact in facts:
        key = normalize_fact(fact)
        if key not in known:
            known.add(key)
            additions.append(fact.strip()[:300])

    if additions:
        updated = current.rstrip()
        for fact in additions:
            updated = f"{updated}\n• {fact}" if updated else f"• {fact}"
        db.set_memory(user_id, updated[:2000])
    return additions
