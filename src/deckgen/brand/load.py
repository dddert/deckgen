"""Брендбук в произвольном формате -> BrandBook (палитра, шрифты, сетка, логотипы, правила).

Поддерживается:
  * токены JSON — W3C Design Tokens ($value/$type), Style Dictionary (value), Tokens Studio / экспорт из Figma
    (type: color / fontFamilies), плоский {"colors": {...}, "fonts": {...}};
  * PDF-гайдлайн — HEX/RGB-коды с подписями, шрифты («Заголовки — …»), правила («не используйте…»);
    если кодов в тексте нет — доминирующие цвета страниц;
  * папка — всё перечисленное + логотипы (logo*, папка logos/) + примеры слайдов .pptx (палитра и шрифты из них).
Приоритет внутри брендбука: токены > PDF > примеры слайдов.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..models import BrandBook, BrandColor, BrandLogo, ColorRole

_HEX = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})(?![0-9a-fA-F])")
_RGB = re.compile(r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})")
_RGB_TXT = re.compile(r"(?:RGB|R\s*G\s*B)\s*:?\s*(\d{1,3})[\s,/]+(\d{1,3})[\s,/]+(\d{1,3})", re.I)
_ROLE_WORDS = [
    (ColorRole.primary, r"primary|brand|main|основн|фирменн|главн"),
    (ColorRole.text, r"text|foreground|ink|font|on-|текст|шрифт"),
    (ColorRole.background, r"background|bg|surface|canvas|фон"),
    (ColorRole.neutral, r"neutral|gray|grey|muted|серы|нейтрал"),
    (ColorRole.accent, r"accent|secondary|highlight|tertiary|дополнит|акцент|вторичн"),
]
_RULE = re.compile(r"не используй|не использовать|запрещ|нельзя|только|должн|минимальн|охранн|clear ?space|"
                   r"do not|don't|never|only|must", re.I)
_IMG = (".png", ".jpg", ".jpeg", ".webp")


def load_brand(path: str | Path) -> BrandBook:
    p = Path(path)
    if p.is_dir():
        return _from_folder(p)
    if p.suffix.lower() == ".json":
        return merge([from_tokens(json.loads(p.read_text(encoding="utf-8-sig")), p.name)])
    if p.suffix.lower() == ".pdf":
        return merge([from_pdf(p)])
    if p.suffix.lower() in _IMG:
        b = BrandBook(name=p.stem, logos=[BrandLogo(path=str(p), variant=logo_variant(p))], sources=[p.name])
        return b
    raise ValueError(f"брендбук: неизвестный формат {p.name} (ожидается .json, .pdf, папка или логотип)")


# ----------------------------------------------------------------------------- токены JSON

def from_tokens(data, source: str = "tokens.json") -> BrandBook:
    b = BrandBook(sources=[f"токены: {source}"])
    leaves: list[tuple[str, object, str]] = []
    _walk(data, [], leaves)
    for path, val, typ in leaves:
        low = path.lower()
        if typ in ("color",) or (isinstance(val, str) and (_HEX.fullmatch(val.strip()) or _RGB.match(val.strip()))):
            hx = to_hex(str(val))
            if hx:
                b.colors.append(BrandColor(hex=hx, role=role_of(low), name=path))
            continue
        if isinstance(val, dict) and ("fontFamily" in val or "font-family" in val):          # составной токен
            fam = first_family(val.get("fontFamily") or val.get("font-family"))
            _set_font(b, low, fam)
            continue
        if typ in ("fontFamily", "fontFamilies") or re.search(r"font[-_ ]?famil|typeface|гарнитур", low) or \
                (re.search(r"font|шрифт", low) and isinstance(val, str) and not re.search(r"\d", val)):
            _set_font(b, low, first_family(val))
            continue
        num = _num(val)
        if num is not None and re.search(r"spacing|space|margin|gap|padding|grid|отступ|поле|сетк", low):
            b.spacing[path] = num
    if b.colors and not any(c.role == ColorRole.primary for c in b.colors):
        b.colors[0].role = ColorRole.primary
    return b


def _walk(node, path: list[str], out: list) -> None:
    if isinstance(node, dict):
        if "$value" in node or "value" in node:
            out.append((".".join(path), node.get("$value", node.get("value")), str(node.get("$type", node.get("type", "")))))
            return
        for k, v in node.items():
            if not str(k).startswith("$"):
                _walk(v, path + [str(k)], out)
    elif isinstance(node, (str, int, float)):
        out.append((".".join(path), node, ""))


def _set_font(b: BrandBook, low: str, fam: str | None) -> None:
    if not fam:
        return
    if re.search(r"head|title|display|h1|h2|заголов", low):
        b.heading_font = b.heading_font or fam
    elif re.search(r"body|text|paragraph|base|основн|текст", low):
        b.body_font = b.body_font or fam
    else:
        b.body_font = b.body_font or fam
        b.heading_font = b.heading_font or fam


def first_family(v) -> str | None:
    if isinstance(v, list):
        v = v[0] if v else None
    if not isinstance(v, str):
        return None
    fam = v.split(",")[0].strip().strip("'\"")
    return fam if fam and fam.lower() not in ("sans-serif", "serif", "monospace", "system-ui") else None


def _num(v) -> float | None:
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*(px|pt|rem|em|%)?\s*", str(v))
    return float(m.group(1)) if m else None


def to_hex(v: str) -> str | None:
    v = v.strip()
    if m := _HEX.search(v):
        h = m.group(1)
        return (h if len(h) == 6 else "".join(c * 2 for c in h)).upper()
    if m := (_RGB.search(v) or _RGB_TXT.search(v)):
        r, g, bl = (int(x) for x in m.groups())
        if max(r, g, bl) <= 255:
            return f"{r:02X}{g:02X}{bl:02X}"
    return None


def role_of(name: str) -> ColorRole:
    """Роль по самому конкретному сегменту пути: «color.brand.accent» — акцент, а не основной из-за «brand»."""
    for seg in reversed(re.split(r"[./]", name.lower()) or [name.lower()]):
        for role, rx in _ROLE_WORDS:
            if re.search(rx, seg):
                return role
    return ColorRole.accent


# ----------------------------------------------------------------------------- PDF-гайдлайн

def from_pdf(p: Path) -> BrandBook:
    b = BrandBook(sources=[f"PDF-гайдлайн: {p.name}"])
    text = _pdf_text(p)
    seen: set[str] = set()
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        hx = to_hex(s) if (_HEX.search(s) or _RGB_TXT.search(s)) else None
        if hx and hx not in seen:
            seen.add(hx)
            name = re.split(r"#|HEX|RGB|R\s*G\s*B", s, maxsplit=1, flags=re.I)[0].strip(" :—–-")
            b.colors.append(BrandColor(hex=hx, role=role_of(name), name=name or hx))
            continue
        m = re.search(r"(заголов\w*|основной текст|текст|headings?|body|шрифт\w*|гарнитур\w*|typeface|font)"
                      r"[^:—–]*[:—–]\s*([A-Z][\w ]{2,40}?)(?:\s+(?:Bold|Regular|Medium|Light|Semibold|ExtraBold|Black))?"
                      r"(?=[,.;(]|$)", s, re.I)
        if m:
            fam = m.group(2).strip()
            _set_font(b, m.group(1).lower(), fam)
            continue
        if _RULE.search(s) and 12 <= len(s) <= 220:
            b.rules.append(s.rstrip("."))
    if not b.colors:                            # гайдлайн без кодов — доминирующие цвета страниц
        b.colors = _dominant_colors(p)
        if b.colors:
            b.notes.append("в PDF нет HEX/RGB-кодов: палитра взята по доминирующим цветам страниц")
    if b.colors and not any(c.role == ColorRole.primary for c in b.colors):
        b.colors[0].role = ColorRole.primary
    return b


def _pdf_text(p: Path) -> str:
    try:
        from pypdf import PdfReader
        return "\n".join((pg.extract_text() or "") for pg in PdfReader(str(p)).pages)
    except Exception:  # noqa: BLE001 — нет pypdf или зашифрованный файл: дальше — цвета по картинке
        return ""


def _dominant_colors(p: Path, pages: int = 3) -> list[BrandColor]:
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return []
    counts: dict[str, int] = {}
    doc = pdfium.PdfDocument(str(p))
    for i in range(min(pages, len(doc))):
        img = doc[i].render(scale=0.6).to_pil().convert("RGB")
        q = img.quantize(colors=12, method=2).convert("RGB")
        for n, (r, g, bl) in q.getcolors(1 << 16) or []:
            if max(r, g, bl) - min(r, g, bl) < 40:            # белый, чёрный, серый — не фирменные
                continue
            hx = f"{r:02X}{g:02X}{bl:02X}"
            counts[hx] = counts.get(hx, 0) + n
    top = sorted(counts, key=lambda h: -counts[h])[:5]
    return [BrandColor(hex=h, role=ColorRole.primary if k == 0 else ColorRole.accent, name=f"цвет {k + 1} со страниц")
            for k, h in enumerate(top)]


# ----------------------------------------------------------------------------- папка

def _from_folder(folder: Path) -> BrandBook:
    parts: list[BrandBook] = []
    logos: list[BrandLogo] = []
    for p in sorted(folder.rglob("*")):
        if not p.is_file():
            continue
        suf = p.suffix.lower()
        try:
            if suf == ".json":
                parts.append(from_tokens(json.loads(p.read_text(encoding="utf-8-sig")), p.name))
            elif suf == ".pdf":
                parts.append(from_pdf(p))
            elif suf in _IMG and (re.search(r"logo|логотип|знак", p.stem, re.I) or "logo" in p.parent.name.lower()):
                logos.append(BrandLogo(path=str(p), variant=logo_variant(p)))
            elif suf == ".pptx":
                parts.append(from_slides(p))
            elif suf == ".svg":
                parts.append(BrandBook(notes=[f"{p.name}: SVG-логотип не растеризуется без cairosvg — нужен PNG"]))
        except Exception as e:  # noqa: BLE001 — один битый файл не отменяет остальной брендбук
            parts.append(BrandBook(notes=[f"{p.name}: не разобран ({type(e).__name__})"]))
    b = merge(parts)
    b.name = folder.name
    b.logos = logos
    if logos:
        b.sources.append("логотипы: " + ", ".join(Path(x.path).name for x in logos))
    return b


def from_slides(p: Path) -> BrandBook:
    """Пример фирменных слайдов (.pptx) — палитра и шрифты тем же разбором, что и у шаблона."""
    import tempfile

    from ..parsing.template import parse_template
    with tempfile.TemporaryDirectory() as tmp:
        tm = parse_template(p, Path(tmp), use_cache=False)
    d = tm.design
    b = BrandBook(sources=[f"примеры слайдов: {p.name}"])
    for c in d.palette:
        if c.role in (ColorRole.primary, ColorRole.accent, ColorRole.text):
            b.colors.append(BrandColor(hex=c.hex, role=c.role, name=c.name))
    title, body = d.role("title"), d.role("body")
    b.heading_font = title.family if title else (d.fonts[0] if d.fonts else None)
    b.body_font = body.family if body else b.heading_font
    return b


def logo_variant(p: Path) -> str:
    """light — светлый знак (для тёмного фона), dark — тёмный (для светлого). По имени, иначе по яркости пикселей."""
    low = p.stem.lower()
    if re.search(r"light|white|negative|inverse|светл|бел|негатив", low):
        return "light"
    if re.search(r"dark|black|positive|тёмн|темн|черн|чёрн", low):
        return "dark"
    try:
        from PIL import Image
        with Image.open(p) as im:
            im = im.convert("RGBA")
            raw = im.resize((64, 64)).tobytes()          # RGBA по 4 байта: getdata() в Pillow 14 убирают
            px = [tuple(raw[i:i + 3]) for i in range(0, len(raw), 4) if raw[i + 3] > 128]
        if px:
            lum = sum(0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in px) / len(px)
            return "light" if lum > 170 else "dark"
    except Exception:  # noqa: BLE001
        pass
    return "any"


# ----------------------------------------------------------------------------- слияние

def merge(parts: list[BrandBook]) -> BrandBook:
    """Токены > PDF > примеры слайдов (порядок в parts не важен — сортируем по источнику)."""
    rank = {"токены": 0, "PDF-гайдлайн": 1, "примеры слайдов": 2}
    parts = sorted(parts, key=lambda b: min((rank.get(s.split(":")[0], 3) for s in b.sources), default=3))
    out = BrandBook()
    seen: set[str] = set()
    for b in parts:
        for c in b.colors:
            if c.hex not in seen:
                seen.add(c.hex)
                out.colors.append(c)
        out.heading_font = out.heading_font or b.heading_font
        out.body_font = out.body_font or b.body_font
        for k, v in b.spacing.items():
            out.spacing.setdefault(k, v)
        out.rules += [r for r in b.rules if r not in out.rules]
        out.sources += b.sources
        out.notes += b.notes
        out.logos += b.logos
    # одна основная роль: первая по приоритету источника
    prim = [c for c in out.colors if c.role == ColorRole.primary]
    for c in prim[1:]:
        c.role = ColorRole.accent
    if out.colors and not prim:
        out.colors[0].role = ColorRole.primary
    return out
