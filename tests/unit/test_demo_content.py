"""Демо-контент шаблона (скриншоты интерфейсов, мокапы, текст картинкой) не попадает в колоду как «декор»."""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
VK_TECH = ROOT / "data" / "templates" / "VK Tech шаблон.pptx"
WORKSPACE = next((ROOT / "data" / "templates").glob("VK_WorkSpace*.pptx"), None)


def _media_of(path: Path, slide: int, shape_id: str) -> str:
    from deckgen.ooxml.reader import PresentationReader
    rs = PresentationReader(path).slides()[slide]
    return next(s.image_part for s in rs.shapes if s.id == shape_id)


@pytest.mark.skipif(not VK_TECH.exists(), reason="нет шаблона датасета")
def test_screenshots_and_text_images_are_content_not_decor():
    from deckgen.ooxml.reader import PresentationReader
    from deckgen.parsing.template import _content_media
    demo = _content_media(PresentationReader(VK_TECH))
    assert _media_of(VK_TECH, 37, "2107") in demo          # интерфейс VK Диска
    assert _media_of(VK_TECH, 42, "2262") in demo          # мокап на фото (тёмный, но с интерфейсом)
    assert _media_of(VK_TECH, 53, "2675") in demo          # «VK Cloud / VK Private Cloud…» картинкой
    assert _media_of(VK_TECH, 6, "460") not in demo        # 3D-спираль — декор бренда
    assert _media_of(VK_TECH, 27, "1122") not in demo      # 3D-шар


@pytest.mark.skipif(WORKSPACE is None, reason="нет шаблона датасета")
def test_dark_stripe_pattern_stays_decor():
    from deckgen.ooxml.reader import PresentationReader
    from deckgen.parsing.template import _content_media
    assert _media_of(WORKSPACE, 23, "799") not in _content_media(PresentationReader(WORKSPACE))


@pytest.mark.skipif(not VK_TECH.exists(), reason="нет шаблона датасета")
def test_demo_samples_are_not_sections(tmp_path):
    from deckgen.models import PictureRole, SlideKind
    from deckgen.parsing.template import parse_template
    tm = parse_template(VK_TECH, tmp_path, use_cache=False)
    s37 = next(t for t in tm.slides if t.index == 37)
    assert s37.kind != SlideKind.section
    assert any(p.role == PictureRole.photo and p.box.area > 0.5 for p in s37.pictures)
    s53 = next(t for t in tm.slides if t.index == 53)
    assert not s53.usable and "демо-контент" in s53.reason
