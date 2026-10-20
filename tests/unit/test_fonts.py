"""Поиск TTF гарнитуры: начертания в имени файла, без ложных префиксов; HTML встраивает только OFL из assets/fonts."""
from __future__ import annotations

from pathlib import Path

from deckgen.models import DesignSystem
from deckgen.parsing import fonts
from deckgen.render import html


def _index(monkeypatch, tmp_path: Path, names: list[str]) -> None:
    for n in names:
        (tmp_path / n).write_bytes(b"")
    monkeypatch.setattr(fonts, "_SEARCH_DIRS", [tmp_path])
    fonts._font_index.cache_clear()


def test_style_suffixes_and_no_false_prefix(monkeypatch, tmp_path):
    _index(monkeypatch, tmp_path, ["arial.ttf", "arialbd.ttf", "PLAYBILL.TTF", "Play-Regular.ttf", "Play-Bold.ttf"])
    try:
        assert fonts.find_font_file("Arial").name == "arial.ttf"
        assert fonts.find_font_file("Arial", bold=True).name == "arialbd.ttf"      # Windows: «bd» = bold
        assert fonts.find_font_file("Play").name == "Play-Regular.ttf"
        assert fonts.find_font_file("Play", bold=True).name == "Play-Bold.ttf"
        (tmp_path / "Play-Regular.ttf").unlink()
        (tmp_path / "Play-Bold.ttf").unlink()
        fonts._font_index.cache_clear()
        assert fonts.find_font_file("Play") is None                                 # не «Playbill»
    finally:
        fonts._font_index.cache_clear()


def test_html_embeds_only_asset_fonts(monkeypatch, tmp_path):
    ofl = tmp_path / "assets"
    ofl.mkdir()
    (ofl / "Play-Regular.ttf").write_bytes(b"ttf")
    (tmp_path / "arial.ttf").write_bytes(b"ttf")
    monkeypatch.setattr(html, "ASSET_FONTS", ofl)
    design = DesignSystem.model_construct(font_files={"Play|r": str(ofl / "Play-Regular.ttf"),
                                                      "Arial|r": str(tmp_path / "arial.ttf")})
    css = html._font_faces(design)
    assert "font-family:'Play'" in css and "Arial" not in css
    assert html._family_css("Play").endswith('"Segoe UI",Arial,sans-serif') and "inherit" not in html._family_css("Play")
