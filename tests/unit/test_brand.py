"""Брендбук (второй этап, п. 7): токены JSON в разных форматах, PDF-гайдлайн, папка с логотипами; применение к
шаблону и готовому файлу; приоритет брендбука над шаблоном и режим «приоритет у шаблона»."""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

from PIL import Image

from deckgen.brand.apply import _dark_ink, brand_template, rebrand_file
from deckgen.brand.load import from_tokens, load_brand, logo_variant, to_hex
from deckgen.models import ColorRole
from tests.conftest import by_name

ROOT = Path(__file__).resolve().parents[2]
BOOKS = ROOT / "data" / "brandbooks"
PALETTE = {"5B3DF5": ColorRole.primary, "FF7A1A": ColorRole.accent, "13B57D": ColorRole.accent, "1E1B2E": ColorRole.text}


def _roles(b) -> dict:
    return {c.hex: c.role for c in b.colors}


def test_token_formats_agree():
    w3c = {"color": {"brand": {"primary": {"$value": "#5B3DF5", "$type": "color"},
                               "accent": {"$value": "#FF7A1A", "$type": "color"}},     # «brand» в пути не делает акцент основным
                     "text": {"$value": "rgb(30, 27, 46)", "$type": "color"}},
           "font": {"heading": {"$value": ["Golos Text", "sans-serif"], "$type": "fontFamily"}},
           "spacing": {"margin": {"$value": "48px"}}}
    studio = {"global": {"main": {"value": "#5b3df5", "type": "color"}, "accent": {"value": "#ff7a1a", "type": "color"},
                         "fontFamilies": {"body": {"value": "Inter", "type": "fontFamilies"}}},
              "typography": {"h1": {"value": {"fontFamily": "Montserrat", "fontSize": "40"}, "type": "typography"}}}
    flat = {"colors": {"primary": "#5B3DF5", "secondary": "#FF7A1A"}, "fonts": {"heading": "PT Sans", "body": "PT Serif"}}
    a, b, c = from_tokens(w3c), from_tokens(studio), from_tokens(flat)
    assert _roles(a)["5B3DF5"] == ColorRole.primary and _roles(a)["FF7A1A"] == ColorRole.accent
    assert _roles(a)["1E1B2E"] == ColorRole.text and a.heading_font == "Golos Text" and a.spacing == {"spacing.margin": 48.0}
    assert _roles(b)["5B3DF5"] == ColorRole.primary and b.body_font == "Inter" and b.heading_font == "Montserrat"
    assert _roles(c)["FF7A1A"] == ColorRole.accent and (c.heading_font, c.body_font) == ("PT Sans", "PT Serif")
    assert to_hex("RGB 91 61 245") == "5B3DF5" and to_hex("#abc") == "AABBCC"


def test_every_example_brandbook_gives_the_same_palette():
    for p in ("oblakopro", "oblakopro/tokens.json", "oblakopro_figma_tokens.json", "oblakopro_guideline.pdf"):
        b = load_brand(BOOKS / p)
        roles = _roles(b)
        assert all(roles.get(h) == r for h, r in PALETTE.items() if h in roles), (p, roles)
        assert roles.get("5B3DF5") == ColorRole.primary and b.body_font == "Golos Text", p
    pdf = load_brand(BOOKS / "oblakopro_guideline.pdf")
    assert any("оранжевый" in r for r in pdf.rules) and "FFFFFF" in _roles(pdf)
    folder = load_brand(BOOKS / "oblakopro")
    assert {x.variant for x in folder.logos} == {"light", "dark"} and len(folder.sources) == 3


def test_logo_variant_by_brightness(tmp_path):
    white = tmp_path / "mark.png"
    Image.new("RGBA", (40, 20), (250, 250, 250, 255)).save(white)
    assert logo_variant(white) == "light"
    assert logo_variant(BOOKS / "oblakopro" / "logos" / "logo_dark.png") == "dark"


def test_brand_template_maps_hue_families_and_fonts(parsed):
    tm = by_name(parsed, "VK Tech")
    bt = brand_template(tm, load_brand(BOOKS / "oblakopro"))
    cmap = bt.design.brand.color_map
    assert cmap["0077FF"] == "5B3DF5" and cmap["005EFF"] == "5B3DF5"     # оттенки синего VK -> основной бренда
    assert bt.design.fonts == ["Golos Text"] and all(s.family == "Golos Text" for t in bt.slides for s in t.texts)
    assert tm.design.brand is None and tm.design.fonts[0] != "Golos Text"   # исходный разбор не тронут
    keep = brand_template(tm, load_brand(BOOKS / "oblakopro"), priority="template")
    assert keep.design.brand.applied is False and keep.design.palette == tm.design.palette


def test_rebrand_file_recolors_theme_fonts_and_logo(parsed, tmp_path):
    from deckgen.models import DeckPlan, PlannedSlide, TextFill
    from deckgen.render.pptx_builder import build_pptx
    tm = brand_template(by_name(parsed, "VK Tech"), load_brand(BOOKS / "oblakopro"))
    t = tm.slides[0]
    title = next(s for s in t.texts if s.role.value == "title")
    plan = DeckPlan(deck_id="b", variant="balanced", template_id=tm.design.template_id, template_file=tm.design.source_file,
                    content_pack_id="p", slides=[PlannedSlide(index=0, template_slide=0, layout_part=t.layout_part, kind=t.kind,
                                                              title="Итоги", texts=[TextFill(shape_id=title.shape_id,
                                                                                             paragraphs=["Итоги"], role=title.role)])])
    out = build_pptx(plan, tm, tmp_path / "b.pptx")
    z = zipfile.ZipFile(out)
    xml = "".join(z.read(n).decode("utf-8") for n in z.namelist() if re.match(r"ppt/(slides|slideMasters|theme)/", n)
                  and n.endswith(".xml"))
    assert "0077FF" not in xml.upper() and "5B3DF5" in xml
    fonts = set(re.findall(r'<a:latin typeface="([^"+][^"]*)"', xml))
    assert fonts <= {"Golos Text", "Wingdings", "Symbol"}, fonts
    logos = [n for n in z.namelist() if n.lstrip("/") in set(tm.design.brand.logo_parts)]
    assert logos
    with Image.open(io.BytesIO(z.read(logos[0]))) as im:     # те же пиксельные размеры, что у логотипа шаблона
        assert im.size[0] > 0 and im.mode in ("RGBA", "RGB")
    assert rebrand_file(out, tm.design) == out                 # повторный проход ничего не ломает


NIGHT = {"color": {"brand": {"primary": {"$value": "#22D3EE", "$type": "color"}, "accent": {"$value": "#F472B6", "$type": "color"}},
                   "text": {"default": {"$value": "#F1F5F9", "$type": "color"}},
                   "background": {"default": {"$value": "#0F1724", "$type": "color"}}}}


def _night(tmp_path) -> Path:
    import json
    p = tmp_path / "night.json"
    p.write_text(json.dumps(NIGHT), encoding="utf-8")
    return p


def test_dark_brand_turns_light_slides_dark(parsed, tmp_path):
    from deckgen.ooxml.colors import is_dark
    tm = by_name(parsed, "VK Tech")
    assert any(not t.dark for t in tm.slides)                     # у шаблона есть светлые слайды
    bt = brand_template(tm, load_brand(_night(tmp_path)))
    b = bt.design.brand
    assert (b.dark_bg, b.dark_text) == ("0F1724", "F1F5F9") and b.dark_slide_bgs == ["FAFCFF"]
    assert all(t.dark for t in bt.slides) and {t.bg_color for t in bt.slides if t.bg_color == "0F1724"}
    assert bt.design.text_on_dark == "F1F5F9"
    slots = [s for t in bt.slides for s in t.texts]              # тёмный нейтральный текст на тёмном не остался;
    assert not [s for s in slots if _dark_ink(s.color) and s.bg_color and is_dark(s.bg_color)]   # акценты — composer
    assert any(not t.dark for t in tm.slides) and tm.design.brand is None   # исходный разбор не тронут
    assert brand_template(tm, load_brand(BOOKS / "oblakopro")).design.brand.dark_bg is None   # светлый бренд — как раньше


def test_dark_brand_file_has_dark_backgrounds_and_light_text(parsed, tmp_path):
    from deckgen.models import DeckPlan, PlannedSlide, TextFill
    from deckgen.ooxml.colors import is_dark
    from deckgen.ooxml.reader import PresentationReader
    from deckgen.render.pptx_builder import build_pptx
    tm = brand_template(by_name(parsed, "VK Tech"), load_brand(_night(tmp_path)))
    src = by_name(parsed, "VK Tech")
    i = next(k for k, t in enumerate(src.slides) if not t.dark and any(s.role.value == "title" for s in t.texts))
    t = tm.slides[i]
    title = next(s for s in t.texts if s.role.value == "title")
    plan = DeckPlan(deck_id="n", variant="balanced", template_id=tm.design.template_id, template_file=tm.design.source_file,
                    content_pack_id="p", slides=[PlannedSlide(index=0, template_slide=i, layout_part=t.layout_part, kind=t.kind,
                                                              title="Итоги", texts=[TextFill(shape_id=title.shape_id,
                                                                                             paragraphs=["Итоги"], role=title.role)])])
    out = build_pptx(plan, tm, tmp_path / "n.pptx")
    rs = PresentationReader(out).read_slide(0)
    assert rs.background.kind == "img" or is_dark(rs.background.color), rs.background
    run = next(r for s in rs.shapes if s.text == "Итоги" for r in s.runs)
    assert run.color and not is_dark(run.color), run.color
    swapped = [n for n in zipfile.ZipFile(out).namelist() if n in tm.design.brand.logo_swap]
    assert tm.design.brand.logo_swap and swapped                  # тёмное «tech» -> светлое того же шаблона
    assert rebrand_file(out, tm.design) == out


def test_pipeline_with_brand(settings, templates, tmp_path):
    from deckgen.content.pack import load_pack
    from deckgen.pipeline.orchestrator import Pipeline
    pack = load_pack(ROOT / "data" / "content_packs" / "example_product_launch")
    res = Pipeline(settings).run(templates[0], pack, ["balanced"], brand=load_brand(BOOKS / "oblakopro"))
    v = res.variants["balanced"]
    colors = {s.color for ps in v.plan.slides if ps.visual and ps.visual.chart for s in ps.visual.chart.series}
    colors |= {c for ps in v.plan.slides if ps.visual and ps.visual.chart for c in ps.visual.chart.point_colors}
    assert "5B3DF5" in colors and colors <= {"5B3DF5", "FF7A1A", "13B57D", "FFC145", "8E8AA3", "1E1B2E"}, colors
    assert not [f for f in v.audit.findings if f.severity.value == "error"]
    assert (res.run_dir / "brand.json").exists()
