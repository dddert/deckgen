"""Примеры брендбуков к решению (второй этап, п. 7): один вымышленный бренд «ОблакоПро» в разных форматах.

  data/brandbooks/oblakopro/                 папка: tokens.json (W3C Design Tokens) + guideline.pdf + logos/*.png
  data/brandbooks/oblakopro_figma_tokens.json экспорт токенов из Figma (плагин Tokens Studio)
  data/brandbooks/oblakopro_guideline.pdf    только PDF-гайдлайн (без токенов — палитра и шрифты из текста)

Запуск: python scripts/make_brandbooks.py   (нужны pillow и fpdf2: pip install fpdf2; шрифт Play — scripts/fetch_fonts.py)
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "brandbooks"
FONTS = ROOT / "assets" / "fonts"

BRAND = {
    "primary": ("Основной фиолетовый", "5B3DF5"),
    "accent": ("Дополнительный оранжевый", "FF7A1A"),
    "accent2": ("Акцентный зелёный", "13B57D"),
    "accent3": ("Акцентный жёлтый", "FFC145"),
    "text": ("Текст", "1E1B2E"),
    "background": ("Фон", "FFFFFF"),
    "neutral": ("Нейтральный серый", "8E8AA3"),
}
HEADING, BODY = "Golos Text", "Golos Text"
RULES = [
    "Логотип размещается только в правом или левом верхнем углу, охранное поле — высота знака",
    "Не используйте оранжевый для основного текста: только для акцентов и графиков",
    "На тёмном фоне используйте только светлую версию логотипа",
    "В графиках первая серия — основной фиолетовый, вторая — оранжевый, третья — зелёный",
    "Минимальный кегль текста на слайде — 14 pt",
]


def tokens_w3c() -> dict:
    return {
        "color": {
            "brand": {"primary": {"$value": "#5B3DF5", "$type": "color", "$description": BRAND["primary"][0]},
                      "accent": {"$value": "#FF7A1A", "$type": "color"},
                      "accent-2": {"$value": "#13B57D", "$type": "color"},
                      "accent-3": {"$value": "#FFC145", "$type": "color"}},
            "text": {"default": {"$value": "#1E1B2E", "$type": "color"}},
            "background": {"default": {"$value": "#FFFFFF", "$type": "color"}},
            "neutral": {"500": {"$value": "#8E8AA3", "$type": "color"}},
        },
        "font": {"heading": {"$value": [HEADING, "sans-serif"], "$type": "fontFamily"},
                 "body": {"$value": [BODY, "sans-serif"], "$type": "fontFamily"}},
        "spacing": {"slide-margin": {"$value": "48px", "$type": "dimension"},
                    "grid-gap": {"$value": "24px", "$type": "dimension"}},
    }


def tokens_figma() -> dict:
    """Tokens Studio for Figma: наборы global/semantic, тип color / fontFamilies / typography."""
    return {
        "global": {
            "violet": {"500": {"value": "#5B3DF5", "type": "color"}},
            "orange": {"500": {"value": "#FF7A1A", "type": "color"}},
            "green": {"500": {"value": "#13B57D", "type": "color"}},
            "fontFamilies": {"heading": {"value": HEADING, "type": "fontFamilies"},
                             "body": {"value": BODY, "type": "fontFamilies"}},
        },
        "semantic": {
            "primary": {"value": "#5B3DF5", "type": "color"},
            "accent": {"value": "#FF7A1A", "type": "color"},
            "text": {"value": "#1E1B2E", "type": "color"},
            "typography": {"h1": {"value": {"fontFamily": HEADING, "fontWeight": "700", "fontSize": "40"},
                                  "type": "typography"}},
        },
    }


def _font(bold: bool, size: int):
    p = FONTS / ("Play-Bold.ttf" if bold else "Play-Regular.ttf")
    return ImageFont.truetype(str(p), size) if p.exists() else ImageFont.load_default()


def logo(path: Path, light: bool) -> None:
    """Знак (облако из трёх кругов в скруглённом квадрате) + надпись. light — белый вариант для тёмного фона."""
    W, H = 1200, 300
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    mark = (255, 255, 255) if light else tuple(int(BRAND["primary"][1][i:i + 2], 16) for i in (0, 2, 4))
    inner = tuple(int(BRAND["primary"][1][i:i + 2], 16) for i in (0, 2, 4)) if light else (255, 255, 255)
    d.rounded_rectangle((20, 30, 260, 270), radius=56, fill=mark)
    for cx, cy, r in ((105, 165, 46), (155, 140, 60), (195, 170, 40)):
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=inner)
    d.rectangle((70, 165, 225, 210), fill=inner)
    text = (255, 255, 255) if light else tuple(int(BRAND["text"][1][i:i + 2], 16) for i in (0, 2, 4))
    d.text((300, 70), "ОблакоПро", font=_font(True, 150), fill=text)
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)


def guideline(path: Path, logo_dark: Path) -> None:
    from fpdf import FPDF
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(False)
    pdf.add_font("Play", "", str(FONTS / "Play-Regular.ttf"))
    pdf.add_font("Play", "B", str(FONTS / "Play-Bold.ttf"))
    pdf.set_creation_date(__import__("datetime").datetime(2026, 12, 31, 12, 0, 0))

    def page(title: str) -> None:
        pdf.add_page()
        pdf.set_font("Play", "B", 28)
        pdf.set_text_color(30, 27, 46)
        pdf.set_xy(20, 18)
        pdf.cell(0, 14, title)

    page("ОблакоПро — фирменный стиль")
    pdf.image(str(logo_dark), x=20, y=60, w=160)
    pdf.set_font("Play", "", 14)
    pdf.set_xy(20, 120)
    pdf.multi_cell(250, 8, "Гайдлайн для презентаций: цвета, шрифты, сетка и правила использования логотипа.")

    page("Цвета")
    y = 42
    for key in ("primary", "accent", "accent2", "accent3", "text", "background", "neutral"):
        name, hx = BRAND[key]
        r, g, b = (int(hx[i:i + 2], 16) for i in (0, 2, 4))
        pdf.set_fill_color(r, g, b)
        pdf.set_draw_color(200, 200, 210)
        pdf.rect(20, y, 22, 12, style="DF")
        pdf.set_font("Play", "", 13)
        pdf.set_xy(48, y + 2)
        pdf.cell(0, 8, f"{name} — HEX #{hx} · RGB {r} {g} {b}")
        y += 19

    page("Шрифты и сетка")
    pdf.set_font("Play", "", 15)
    for k, line in enumerate([f"Заголовки — {HEADING} Bold", f"Основной текст — {BODY} Regular",
                              "Поля слайда — 48 px, расстояние между колонками — 24 px"]):
        pdf.set_xy(20, 45 + 14 * k)
        pdf.cell(0, 8, line)

    page("Правила")
    pdf.set_font("Play", "", 14)
    for k, rule in enumerate(RULES):
        pdf.set_xy(20, 45 + 14 * k)
        pdf.cell(0, 8, rule + ".")
    pdf.output(str(path))


def main(out: Path = OUT) -> Path:
    folder = out / "oblakopro"
    logos = folder / "logos"
    logo(logos / "logo_dark.png", light=False)
    logo(logos / "logo_light.png", light=True)
    (folder / "tokens.json").write_text(json.dumps(tokens_w3c(), ensure_ascii=False, indent=2), encoding="utf-8")
    guideline(folder / "guideline.pdf", logos / "logo_dark.png")
    shutil.copy(folder / "guideline.pdf", out / "oblakopro_guideline.pdf")
    (out / "oblakopro_figma_tokens.json").write_text(json.dumps(tokens_figma(), ensure_ascii=False, indent=2),
                                                     encoding="utf-8")
    (out / "README.md").write_text(README, encoding="utf-8")
    return out


README = """# Примеры брендбуков (второй этап, п. 7)

Вымышленный бренд «ОблакоПро» в форматах, которые принимает сервис (`deckgen run … --brand <путь>` или загрузка в UI).
Пересоздаются командой `python scripts/make_brandbooks.py`.

| путь | формат | что из него берётся |
|---|---|---|
| `oblakopro/` | папка | всё ниже + логотипы `logos/logo_dark.png` (для светлого фона) и `logo_light.png` (для тёмного) |
| `oblakopro/tokens.json` | W3C Design Tokens (`$value`, `$type`) | палитра с ролями, шрифты заголовков и текста, отступы |
| `oblakopro_figma_tokens.json` | экспорт из Figma (Tokens Studio: `value`, `type: color / fontFamilies`) | то же |
| `oblakopro_guideline.pdf` | PDF-гайдлайн | HEX/RGB с подписями → роли цветов, «Заголовки — …» → шрифты, правила использования |

Палитра: основной фиолетовый #5B3DF5, оранжевый #FF7A1A, зелёный #13B57D, жёлтый #FFC145, текст #1E1B2E.
Шрифт: Golos Text. При конфликте с шаблоном побеждает брендбук (`config.yaml: brand.priority`).
"""


if __name__ == "__main__":
    print(main())
