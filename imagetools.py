"""Бесплатные инструменты изображений для ARMANI AI (аналог утилит из «списка»):
• remove_bg — вырезание фона (прозрачный PNG): растущий от границ залив региона
  с локальным допуском; сложный/пёстрый фон → None (честный отказ вместо брака).
• enhance_image — улучшение качества: апскейл ×2 LANCZOS + детализация/резкость.

Без внешних API и GPU: мгновенно, бесплатно, работает всегда (Pillow).
"""
import io
from collections import deque

_TOL = 26          # локальный допуск роста региона (перепады фона/градиенты)
_GLOBAL_TOL = 95   # жёсткая граница от среднего цвета границы (шум не протечёт)


def remove_bg(data: bytes) -> bytes | None:
    """Убирает фон: BFS от пикселей границы, локальный допуск по цвету.
    Возвращает PNG с альфой или None, если фон слишком сложный."""
    try:
        from PIL import Image, ImageFilter

        im = Image.open(io.BytesIO(data)).convert("RGB")
        im.thumbnail((1400, 1400))
        w, h = im.size
        px = im.load()

        # средний цвет границы — глобальная привязка (шум на границе не пустит залив внутрь объекта)
        border: list[tuple[int, int]] = [(x, 0) for x in range(w)] + [(x, h - 1) for x in range(w)] \
            + [(0, y) for y in range(h)] + [(w - 1, y) for y in range(h)]
        br = sum(px[p][0] for p in border) // len(border)
        bg_g = sum(px[p][1] for p in border) // len(border)
        bb = sum(px[p][2] for p in border) // len(border)

        def _d2(c1, c2) -> int:
            return (c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2

        seen: set[tuple[int, int]] = set()
        q: deque = deque()
        for p in border:
            if p not in seen:
                seen.add(p)
                q.append(p)
        while q:
            x, y = q.popleft()
            c = px[x, y]
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if 0 <= nx < w and 0 <= ny < h and (nx, ny) not in seen:
                    nc = px[nx, ny]
                    if _d2(nc, c) <= _TOL ** 2 and _d2(nc, (br, bg_g, bb)) <= _GLOBAL_TOL ** 2:
                        seen.add((nx, ny))
                        q.append((nx, ny))

        filled = len(seen) / (w * h)
        if not (0.05 < filled < 0.97):
            return None  # фон пёстрый/сложный или кадр однотонный — не рискуем

        alpha = Image.new("L", (w, h), 255)
        ap = alpha.load()
        for p in seen:
            ap[p[0], p[1]] = 0
        alpha = alpha.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(0.6))
        out = im.convert("RGBA")
        out.putalpha(alpha)
        buf = io.BytesIO()
        out.save(buf, "PNG")
        return buf.getvalue()
    except Exception:
        return None


def enhance_image(data: bytes) -> bytes:
    """Улучшение качества: апскейл ×2 (LANCZOS) + резкость + лёгкий контраст.
    Крупные кадры (уже >2048px) не растягиваем — только детализация."""
    from PIL import Image, ImageEnhance

    im = Image.open(io.BytesIO(data))
    im = im.convert("RGB")
    if max(im.size) < 2048:
        im = im.resize((im.width * 2, im.height * 2), Image.LANCZOS)
    im = ImageEnhance.Sharpness(im).enhance(1.7)
    im = ImageEnhance.Contrast(im).enhance(1.06)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90, optimize=True)
    return buf.getvalue()
