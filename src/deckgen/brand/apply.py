"""Применение брендбука: дизайн-система шаблона -> брендовая, готовый .pptx -> ребрендинг.

1. `brand_template(tm, brand)` — копия разобранного шаблона: палитра (основной/акценты/текст) заменена цветами
   бренда, гарнитуры — шрифтами бренда. От неё строятся графики, подбирается читаемый цвет текста, меряется
   текст и работает аудит. Карта «цвет шаблона -> цвет бренда» и «шрифт -> шрифт» сохраняется в design.brand.
2. `rebrand_file(pptx, design)` — по этой карте правится готовый файл: явные цвета и цвета темы в слайдах,
   макетах, мастерах и теме; шрифты текста и темы (major/minor); картинка логотипа шаблона -> логотип бренда
   нужного варианта (светлый на тёмном фоне, тёмный на светлом), вписанный без искажения пропорций.
Приоритет (config brand.priority): brand — брендбук побеждает при конфликте; template — шаблон не меняется.
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

from lxml import etree

from ..models import BrandApplied, BrandBook, ColorRole, ColorToken, TemplateModel
from ..ooxml.colors import _COLOR_TAGS, DEFAULT_CLRMAP, ColorContext, Theme, distance

_XML_PARTS = re.compile(r"^ppt/(slides|slideLayouts|slideMasters|theme|charts)/[^/]+\.xml$")
_KEEP_FONTS = {"Wingdings", "Wingdings 2", "Wingdings 3", "Symbol", "Webdings", "Marlett"}   # значки, а не текст


def brand_template(tm: TemplateModel, brand: BrandBook, priority: str = "brand", replace_logo: bool = True) -> TemplateModel:
    tm = tm.model_copy(deep=True)
    d = tm.design
    applied = BrandApplied(name=brand.name, rules=brand.rules, notes=list(brand.notes))
    if priority != "brand":
        applied.applied = False
        applied.notes.append("приоритет у шаблона (brand.priority=template): брендбук разобран, но не применён")
        d.brand = applied
        return tm

    # --- цвета: основной шаблона -> основной бренда, акценты -> акценты по порядку, текст -> текст
    b_primary = brand.color(ColorRole.primary)
    b_accents = [c.hex for c in brand.colors if c.role == ColorRole.accent]
    b_text = brand.color(ColorRole.text)
    targets = [x for x in [b_primary] + b_accents if x]
    t_brand = sorted((c for c in d.palette if c.role in (ColorRole.primary, ColorRole.accent)),
                     key=lambda c: (c.role != ColorRole.primary, -c.usage))
    cmap: dict[str, str] = {}
    if targets and t_brand:
        # оттенки основного цвета шаблона (синие #0077FF, #005EFF, #007DEA…) -> основной бренда;
        # остальные цвета — по семействам тона, каждому семейству свой акцент бренда по порядку использования
        families: list[list[str]] = []
        for c in t_brand:
            fam = next((f for f in families if _same_hue(f[0], c.hex)), None)
            if fam is None:
                families.append([c.hex])
            else:
                fam.append(c.hex)
        for k, fam in enumerate(families):
            for hx in fam:
                cmap.setdefault(hx, targets[k] if k < len(targets) else targets[1 + (k - 1) % max(1, len(targets) - 1)]
                                if len(targets) > 1 else targets[0])
    b_neutral = brand.color(ColorRole.neutral)
    if b_neutral:                                 # серые шаблона (подписи, сетка, плашки) -> нейтральный бренда
        for c in d.palette:
            if c.role in (ColorRole.neutral, ColorRole.surface) and 0.2 < _lum(c.hex) < 0.85 and _sat(c.hex) < 0.25:
                cmap.setdefault(c.hex, b_neutral)
    dark = _dark_theme(brand)
    if b_text and not dark:                       # светлый текст тёмной темы — только на её фонах (_apply_dark)
        for c in d.palette:
            if c.role == ColorRole.text and _lum(c.hex) < 0.35 and c.hex not in cmap:   # тёмный текст -> текст бренда
                cmap[c.hex] = b_text
        if _lum(d.text_on_light) < 0.35:
            cmap.setdefault(d.text_on_light, b_text)
            d.text_on_light = b_text
    for c in d.palette:
        c.hex = cmap.get(c.hex, c.hex)
    applied.color_map = cmap
    if dark:
        _apply_dark(tm, applied, *dark, neutral=b_neutral)

    # --- шрифты: заголовочные роли -> шрифт заголовков бренда, остальное -> основной
    head = brand.heading_font or brand.body_font
    body = brand.body_font or brand.heading_font
    fmap: dict[str, str] = {}
    if head or body:
        for r in d.type_scale:
            new = head if r.name in ("title", "subtitle", "number") else body
            if new:
                fmap.setdefault(r.family, new)
                r.family = new
        for f in d.fonts:
            fmap.setdefault(f, body or head)
        d.fonts = list(dict.fromkeys(x for x in [head, body] if x))
        for t in tm.slides:                              # слоты меряются той же гарнитурой, что окажется в файле
            for s in t.texts:
                s.family = s.family if s.family in _KEEP_FONTS else fmap.get(s.family, body or head)
                for part in s.parts:
                    if hasattr(part, "family"):
                        part.family = fmap.get(part.family, part.family)
        _font_files(d)
    applied.font_map, applied.heading_font, applied.body_font = fmap, head, body

    # --- логотипы
    if replace_logo and brand.logos:
        light = next((x.path for x in brand.logos if x.variant == "light"), None)
        dark_logo = next((x.path for x in brand.logos if x.variant == "dark"), None)
        anyl = next((x.path for x in brand.logos), None)
        applied.logo_light, applied.logo_dark = light or anyl, dark_logo or anyl
        applied.logo_parts = sorted(template_logos(tm))
        if not applied.logo_parts:
            applied.notes.append("в шаблоне не найден логотип-картинка: логотип бренда не подставлен")
    elif dark:                                    # своего логотипа у бренда нет: тёмный знак шаблона на тёмном фоне
        applied.logo_swap = _light_logo_swap(tm.design.source_file, sorted(template_logos(tm)))   # пропал бы
    d.brand = applied
    d.notes.append(f"брендбук «{brand.name}»: {len(cmap)} цветов и {len(fmap)} гарнитур заменены, "
                   f"логотипов {len(applied.logo_parts)}")
    return tm


def template_logos(tm: TemplateModel) -> set[str]:
    """Картинки-логотипы шаблона: роль logo у разбора + одна и та же маленькая картинка в одном месте на 3+ слайдах,
    включая декор макетов и мастеров (логотип обычно живёт там, а не на слайде)."""
    from collections import Counter

    from ..models import PictureRole
    from ..ooxml.reader import PresentationReader
    out = {p.media.lstrip("/") for t in tm.slides for p in t.pictures       # логотип во весь слайд не бывает:
           if p.role == PictureRole.logo and p.media and p.box.area < 0.05}  # это фон, подмена дала бы гигантский знак
    try:
        reader = PresentationReader(tm.design.source_file)
    except Exception:  # noqa: BLE001
        return out
    seen: Counter = Counter()
    big: set[str] = set()                        # файл картинки общий: тот же знак во весь слайд — фон, его не трогаем
    mid: set[str] = set()
    for i, sl in enumerate(reader.slides()):
        for s in list(sl.shapes) + list(reader.read_decor(i)):
            if s.kind == "pic" and s.image_part and s.box.area < 0.05:
                seen[(s.image_part.lstrip("/"), round(s.box.x, 2), round(s.box.y, 2))] += 1
                if s.box.y < 0.16 or s.box.y2 > 0.84:   # у края слайда — место логотипа: версия знака для светлого
                    seen[(s.image_part.lstrip("/"), "edge", 0)] += 1   # фона стоит то сверху, то снизу
                else:
                    mid.add(s.image_part.lstrip("/"))   # посреди слайда — маркер списка, иконка, а не логотип
            elif s.kind == "pic" and s.image_part:
                big.add(s.image_part.lstrip("/"))
    edge = {k[0] for k, n in seen.items() if k[1] == "edge" and n >= 3} - mid
    return (out | edge | {k[0] for k, n in seen.items() if k[1] != "edge" and n >= 3}) - big


def _font_files(d) -> None:
    from ..parsing.fonts import find_font_file
    for fam in d.fonts:
        for bold in (False, True):
            p = find_font_file(fam, bold)
            if p:
                d.font_files[f"{fam}|{'b' if bold else 'r'}"] = str(p)


def _same_hue(a: str, b: str, tol: float = 22.0) -> bool:
    import colorsys
    ha, sa, _ = colorsys.rgb_to_hsv(*(int(a[i:i + 2], 16) / 255 for i in (0, 2, 4)))
    hb, sb, _ = colorsys.rgb_to_hsv(*(int(b[i:i + 2], 16) / 255 for i in (0, 2, 4)))
    if min(sa, sb) < 0.15:                       # серые — только с серыми
        return max(sa, sb) < 0.15
    d = abs(ha - hb) * 360
    return min(d, 360 - d) <= tol


def _sat(hx: str) -> float:
    import colorsys
    return colorsys.rgb_to_hsv(*(int(hx[i:i + 2], 16) / 255 for i in (0, 2, 4)))[1]


def _lum(hx: str) -> float:
    r, g, b = (int(hx[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _chroma(hx: str) -> int:
    rgb = [int(hx[i:i + 2], 16) for i in (0, 2, 4)]
    return max(rgb) - min(rgb)


def _light_surface(hx: str | None) -> bool:
    """Светлый нейтральный фон/подложка: белый, #FAFCFF, #EBF3F9. Цветные плашки и акценты — не трогаем."""
    return bool(hx) and len(hx) == 6 and _lum(hx) >= 0.85 and _chroma(hx) < 40


def _dark_ink(hx: str | None) -> bool:
    """Тёмный текст шаблона: чёрный, графит, почти чёрный с оттенком (#001515)."""
    return bool(hx) and len(hx) == 6 and _lum(hx) < 0.35 and (_chroma(hx) < 60 or _lum(hx) < 0.12)


def _mix(a: str, b: str, k: float) -> str:
    return "".join(f"{round(int(a[i:i + 2], 16) * (1 - k) + int(b[i:i + 2], 16) * k):02X}" for i in (0, 2, 4))


def _dark_theme(brand: BrandBook) -> tuple[str, str, str] | None:
    """(фон, поверхность, текст) тёмной темы бренда — тёмный фон и светлый текст; светлый бренд -> None."""
    bg, text = brand.color(ColorRole.background), brand.color(ColorRole.text)
    if not (bg and text) or _lum(bg) >= 0.3 or _lum(text) <= 0.6:
        return None
    bg, text = bg.upper(), text.upper()
    return bg, _mix(bg, text, 0.08), text


def _apply_dark(tm: TemplateModel, applied: BrandApplied, bg: str, surface: str, text: str,
                neutral: str | None = None) -> None:
    """Тёмная тема бренда на светлом шаблоне. Фоны в шаблонах — цвета темы (lt1/bg1), а lt1 же — белый текст
    на титуле, dk1 — фон тёмных слайдов: тему не меняем. Светлые фоны слайдов -> фон бренда, прочие светлые
    подложки (карточки) -> поверхность, тёмный текст -> текст бренда; от фона под текстом composer и аудит
    подбирают читаемый цвет, rebrand_file правит готовый файл теми же правилами."""
    d = tm.design
    slide_bgs = sorted({t.bg_color.upper() for t in tm.slides if _light_surface(t.bg_color)})

    def fill(hx: str | None) -> str | None:
        return (bg if hx.upper() in slide_bgs else surface) if _light_surface(hx) else hx

    def ink(hx: str | None) -> str | None:        # нейтральный текст шаблона (и белый с тёмных слайдов) -> текст бренда
        return text if _dark_ink(hx) or _light_surface(hx) else hx

    for t in tm.slides:
        if _light_surface(t.bg_color):
            t.bg_color, t.dark = bg, True
        for s in t.texts:
            s.bg_color, s.color = fill(s.bg_color), ink(s.color)
            for p in s.parts:
                p.color = ink(p.color)
    for c in d.palette:
        c.hex = ink(c.hex) if c.role == ColorRole.text else fill(c.hex)
    for hx, role, name in ((bg, ColorRole.background, "brand_bg"), (surface, ColorRole.surface, "brand_surface"),
                           (text, ColorRole.text, "brand_text"), (neutral, ColorRole.neutral, "brand_neutral")):
        if hx and all(c.hex != hx for c in d.palette):   # нейтральный бренда — «прочие» столбцы графиков на тёмном
            d.palette.append(ColorToken(name=name, hex=hx, role=role))
    d.text_on_dark, d.text_on_light = text, bg    # на оставшихся светлых плашках — тёмный цвет бренда
    usable = [t for t in tm.slides if t.usable] or tm.slides
    d.dark_share = sum(t.dark for t in usable) / max(1, len(usable))
    applied.dark_bg, applied.dark_surface, applied.dark_text, applied.dark_slide_bgs = bg, surface, text, slide_bgs
    applied.notes.append(f"тёмная тема бренда: светлые фоны шаблона ({', '.join('#' + x for x in slide_bgs) or 'нет'}) "
                         f"-> #{bg}, карточки -> #{surface}, тёмный текст -> #{text}")


def _light_logo_swap(source: str, parts: list[str]) -> dict[str, str]:
    """Тёмные части логотипа шаблона (слово «tech» для светлого фона) -> светлая часть самого шаблона с теми же
    пропорциями (то же слово с титула), файлом во временной папке. Цветной знак (синий квадрат VK) виден и на
    тёмном — его не трогаем; светлой пары нет — часть остаётся как есть."""
    import hashlib
    import tempfile

    from PIL import Image
    info: list[tuple[str, float, float, bytes]] = []          # часть, яркость, w/h, байты
    try:
        z = zipfile.ZipFile(source)
    except Exception:  # noqa: BLE001
        return {}
    with z:
        for p in parts:
            try:
                data = z.read(p.lstrip("/"))
                with Image.open(io.BytesIO(data)) as im:
                    box = im.convert("RGBA").getbbox() or (0, 0, *im.size)
                    raw = im.convert("RGBA").crop(box).resize((48, 48)).tobytes()
            except Exception:  # noqa: BLE001 — EMF/SVG
                continue
            px = [tuple(raw[i:i + 3]) for i in range(0, len(raw), 4) if raw[i + 3] > 128]
            if px:
                lum = sum(0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in px) / len(px)
                info.append((p, lum, (box[2] - box[0]) / max(1, box[3] - box[1]), data))
    out: dict[str, str] = {}
    for p, lum, ar, _ in info:
        if lum >= 110:
            continue
        pair = min((x for x in info if x[1] > 170 and max(x[2], ar) / max(1e-6, min(x[2], ar)) < 1.35),
                   key=lambda x: abs(x[2] - ar), default=None)
        if pair is None:
            continue
        path = Path(tempfile.gettempdir()) / "deckgen_logos" / f"{hashlib.sha1(pair[3]).hexdigest()[:16]}.png"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(io.BytesIO(pair[3])) as im:
                im.save(path, "PNG")
        out[p.lstrip("/")] = str(path)
    return out


# ----------------------------------------------------------------------------- готовый файл

def rebrand_file(path: Path, design) -> Path:
    b = design.brand
    if b is None or not b.applied:
        return path
    src = Path(path).read_bytes()
    out = io.BytesIO()
    cmap = {k.upper(): v.upper() for k, v in b.color_map.items()}
    with zipfile.ZipFile(io.BytesIO(src)) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        ctx = _color_ctx(zin) if b.dark_bg else None
        for item in zin.infolist():
            data = zin.read(item.filename)
            if _XML_PARTS.match(item.filename):
                xml = _rebrand_xml(data.decode("utf-8"), cmap, b, item.filename)
                if ctx is not None and _DARK_PARTS.match(item.filename):
                    xml = _dark_xml(xml, ctx, b)
                data = xml.encode("utf-8")
            elif ctx is not None and item.filename == "ppt/presentation.xml":   # defaultTextStyle — текст по умолчанию
                data = _dark_xml(data.decode("utf-8"), ctx, b).encode("utf-8")
            elif item.filename in {x.lstrip("/") for x in b.logo_parts}:
                data = _logo_bytes(data, item.filename, b) or data
            elif item.filename in b.logo_swap:
                data = _logo_bytes(data, item.filename, b, b.logo_swap[item.filename]) or data
            elif ctx is not None and item.filename.startswith("ppt/media/"):
                data = _dark_card_image(data, b.dark_surface) or data
            zout.writestr(item, data)
    Path(path).write_bytes(out.getvalue())
    return path


def _rebrand_xml(xml: str, cmap: dict[str, str], b: BrandApplied, name: str) -> str:
    if cmap:
        xml = re.sub(r'(<a:srgbClr val=")([0-9A-Fa-f]{6})(")', lambda m: m.group(1) + cmap.get(m.group(2).upper(),
                                                                                                    m.group(2)) + m.group(3), xml)
    for old, new in b.font_map.items():
        if old and new and old != new:
            xml = xml.replace(f'typeface="{old}"', f'typeface="{new}"')
    body = b.body_font or b.heading_font
    if body:                                     # прочие латинские гарнитуры макетов (Calibri по умолчанию) — тоже бренд
        xml = re.sub(r'(<a:latin typeface=")([^"+][^"]*)(")',
                     lambda m: m.group(0) if m.group(2) in _KEEP_FONTS or m.group(2) in (b.heading_font, body)
                     else m.group(1) + body + m.group(3), xml)
    if "/theme/" in name:
        if b.heading_font:
            xml = re.sub(r'(<a:majorFont>\s*<a:latin typeface=")[^"]*(")', lambda m: m.group(1) + b.heading_font + m.group(2), xml)
        if b.body_font:
            xml = re.sub(r'(<a:minorFont>\s*<a:latin typeface=")[^"]*(")', lambda m: m.group(1) + b.body_font + m.group(2), xml)
    return xml


_DARK_PARTS = re.compile(r"^ppt/(slides|slideLayouts|slideMasters)/[^/]+\.xml$")
_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_P = "http://schemas.openxmlformats.org/presentationml/2006/main"


def _color_ctx(z: zipfile.ZipFile) -> ColorContext:
    """Тема и clrMap первого мастера: по ним schemeClr (bg1, lt1, tx1…) сводится к RRGGBB."""
    names = set(z.namelist())
    theme = Theme.from_xml(z.read("ppt/theme/theme1.xml")) if "ppt/theme/theme1.xml" in names else Theme()
    clrmap = dict(DEFAULT_CLRMAP)
    if "ppt/slideMasters/slideMaster1.xml" in names:
        cm = etree.fromstring(z.read("ppt/slideMasters/slideMaster1.xml")).find(f"{{{_P}}}clrMap")
        if cm is not None:
            clrmap.update(cm.attrib)
    return ColorContext(theme, clrmap)


def _dark_xml(xml: str, ctx: ColorContext, b: BrandApplied) -> str:
    """Тёмная тема бренда в части файла: светлый фон слайда -> фон бренда, светлые заливки фигур и ячеек ->
    фон (если это цвет фона слайда) или поверхность, тёмный текст -> текст бренда. Картинки, линии и цветные
    заливки остаются; цвет, уже выбранный под бренд (composer, аудит), не трогаем."""
    root = etree.fromstring(xml.encode("utf-8"))
    own = {x.upper() for x in (b.dark_bg, b.dark_surface, b.dark_text) if x}
    slide_bgs = set(b.dark_slide_bgs)
    for bg in root.iter(f"{{{_P}}}bg"):
        if bg.find(f".//{{{_A}}}blip") is not None:          # картинка во весь слайд — фон дизайнера
            continue
        pr, ref = bg.find(f"{{{_P}}}bgPr"), bg.find(f"{{{_P}}}bgRef")
        holder = ref
        if pr is not None:
            holder = pr.find(f"{{{_A}}}solidFill")
            holder = holder if holder is not None else pr.find(f".//{{{_A}}}gs")
        if _light_surface(ctx.resolve(holder)):
            for ch in list(bg):
                bg.remove(ch)
            pr = etree.SubElement(bg, f"{{{_P}}}bgPr")
            _set_color(etree.SubElement(pr, f"{{{_A}}}solidFill"), b.dark_bg)
            etree.SubElement(pr, f"{{{_A}}}effectLst")
    for tag in (f"{{{_P}}}spPr", f"{{{_A}}}tcPr"):
        for sp in root.iter(tag):
            for sf in sp.findall(f"{{{_A}}}solidFill"):        # прямые дети: заливка, а не линия (a:ln)
                col = ctx.resolve(sf)
                if _light_surface(col) and col not in own:
                    _set_color(sf, b.dark_bg if col in slide_bgs else b.dark_surface)
    for tag in ("rPr", "defRPr", "endParaRPr"):
        for r in root.iter(f"{{{_A}}}{tag}"):
            sf = r.find(f"{{{_A}}}solidFill")
            col = ctx.resolve(sf)
            if (_dark_ink(col) or _light_surface(col)) and col not in own:   # нейтральный текст -> текст бренда
                _set_color(sf, b.dark_text)
    for fr in root.iter(f"{{{_A}}}fontRef"):                  # текст фигуры по стилю (p:style), без своего цвета
        col = ctx.resolve(fr)
        if _dark_ink(col) or _light_surface(col):
            _set_color(fr, b.dark_text)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True).decode("utf-8")


def _dark_card_image(data: bytes, surface: str) -> bytes | None:
    """Карточка-картинка (Google Slides выгружает подложки с тенью в PNG): почти сплошная светлая нейтральная
    заливка -> поверхность бренда, тень и прозрачность сохраняются. Фото, стеклянный декор с бликами и тонкие
    рамки (мало непрозрачных пикселей) не трогаем."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as im:
            fmt = (im.format or "PNG").upper()
            if fmt not in ("PNG", "JPEG"):
                return None
            img = im.convert("RGBA")
    except Exception:  # noqa: BLE001
        return None
    raw = img.resize((64, 64)).tobytes()
    px = [raw[i:i + 4] for i in range(0, len(raw), 4)]
    opaque = [p for p in px if p[3] > 200]
    light = [p for p in opaque if 0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2] >= 225 and max(p[:3]) - min(p[:3]) < 30]
    if len(opaque) < 0.6 * len(px) or len(light) < 0.9 * len(opaque):
        return None
    sr, sg, sb = (int(surface[i:i + 2], 16) for i in (0, 2, 4))
    r, g, b, a = img.split()
    rgb = Image.merge("RGB", (r, g, b))
    bright = Image.eval(rgb.convert("L"), lambda v: 255 if v >= 200 else 0)
    neutral = Image.eval(rgb.convert("HSV").split()[1], lambda v: 255 if v < 40 else 0)   # у светлых S ≈ chroma
    rgb.paste((sr, sg, sb), mask=Image.composite(bright, Image.new("L", img.size, 0), neutral))
    out = Image.merge("RGBA", (*rgb.split(), a))
    buf = io.BytesIO()
    if fmt == "JPEG":
        out.convert("RGB").save(buf, "JPEG", quality=92)
    else:
        out.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def _set_color(holder, hx: str) -> None:
    for ch in list(holder):
        if etree.QName(ch).localname in _COLOR_TAGS:
            holder.remove(ch)
    el = etree.Element(f"{{{_A}}}srgbClr")
    el.set("val", hx)
    holder.insert(0, el)


def _logo_bytes(data: bytes, name: str, b: BrandApplied, src: str | None = None) -> bytes | None:
    """Логотип бренда (или src) в рамке исходной картинки: те же пиксельные размеры, вписан по центру без искажения."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as orig:
            w, h = orig.size
            o = orig.convert("RGBA")
            raw = o.resize((48, 48)).tobytes()           # RGBA по 4 байта: getdata() в Pillow 14 убирают
            px = [tuple(raw[i:i + 3]) for i in range(0, len(raw), 4) if raw[i + 3] > 128]
            bright = bool(px) and sum(0.2126 * r + 0.7152 * g + 0.0722 * bl for r, g, bl in px) / len(px) > 170
            fmt = (orig.format or "PNG").upper()
    except Exception:  # noqa: BLE001 — EMF/SVG логотипа шаблона не трогаем
        return None
    if src is None:
        src = b.logo_light if bright or b.dark_bg else b.logo_dark   # светлый знак шаблона стоял на тёмном фоне;
        src = src or b.logo_dark or b.logo_light                     # в тёмной теме бренда тёмных фонов не остаётся
    if not src:
        return None
    with Image.open(src) as logo:
        logo = logo.convert("RGBA")
        k = min(w / logo.width, h / logo.height)
        logo = logo.resize((max(1, int(logo.width * k)), max(1, int(logo.height * k))), Image.LANCZOS)
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    canvas.paste(logo, ((w - logo.width) // 2, (h - logo.height) // 2), logo)
    buf = io.BytesIO()
    if fmt in ("JPEG", "JPG"):                           # у JPEG нет прозрачности: фон по яркости знака
        bg = (20, 20, 24) if bright else (255, 255, 255)
        flat = Image.new("RGB", (w, h), bg)
        flat.paste(canvas, (0, 0), canvas)
        flat.save(buf, "JPEG", quality=92)
    else:
        canvas.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def nearest_brand(hx: str, design) -> str:
    """Цвет шаблона, которого нет в карте, — ближайший цвет палитры бренда (для отчёта/проверок)."""
    pal = [c.hex for c in design.palette]
    return min(pal, key=lambda p: distance(p, hx)) if pal else hx
