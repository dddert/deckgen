"""Защита текста слайдов: обрывы после сокращения, имена файлов, заголовок-вывод про то, что на графике,
подпись источника у таблицы образца."""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STAGE2 = ROOT / "data" / "content_packs" / "stage2_cloud_review"


@pytest.mark.parametrize("short, full, want", [
    ("Утвердите бюджет партнёрской", "Решите: утвердить бюджет на партнёрскую сеть", "Утвердите бюджет"),
    ("Партнёры дают треть новых", "Партнёры и интеграторы дают треть новых клиентов", "Партнёры дают треть"),
    ("Рост ключевых показателей", "Рост ключевых показателей в 2026 году", "Рост ключевых показателей"),
    ("Расходы на новую инфраструктуру", "Расходы на новую инфраструктуру выросли на 22%",
     "Расходы на новую инфраструктуру"),
    ("Выручка выросла в 2,6 раза", "Выручка выросла в 2,6 раза за два года", "Выручка выросла в 2,6 раза"),
])
def test_shortened_text_does_not_end_on_orphan_adjective(short, full, want):
    from deckgen.composing.writer import no_dangling
    assert no_dangling(short, full) == want


def test_filename_alone_is_not_slide_text():
    from deckgen.composing.writer import _drop_filenames
    out = _drop_filenames({"a": ["Support_tickets.csv"], "b": ["«monthly_metrics.csv»"],
                           "c": ["Данные regions.xlsx: рост 41%"], "d": ["Версия 2.0 вышла"]})
    assert out["a"] == [] and out["b"] == []
    assert out["c"] == ["Данные regions.xlsx: рост 41%"] and out["d"] == ["Версия 2.0 вышла"]


def test_title_is_about_the_plotted_measure():
    """Полосы — выручка по регионам; «Поволжье растёт на 41%» — про другую колонку: в тезисы, не в заголовок."""
    from deckgen.analytics.story import about_chart, build_story
    from deckgen.content.pack import load_pack
    pack = load_pack(STAGE2)
    t = next(x for x in pack.tables if x.id.startswith("regions"))
    st = build_story(t, pack.source_text)
    assert "Выручка" in st.chart.series[0].name
    assert all(about_chart(st, x) for x in [st.title, *st.alt_titles])
    assert any("41%" in p for p in [st.title, *st.points])        # факт о росте — на слайде, но не заголовком сам по себе


def test_template_table_keeps_source_line(settings):
    """WorkSpace: справочник заполняет таблицу образца — подпись источника всё равно есть; заголовки не обрывки."""
    from pptx import Presentation

    from deckgen.content.pack import load_pack
    from deckgen.pipeline.orchestrator import Pipeline
    from deckgen.render.pptx_builder import SOURCE_NOTE
    tpl = next((p for p in (ROOT / "data" / "templates").glob("*WorkSpace*.pptx")), None)
    if tpl is None:
        pytest.skip("нет шаблона WorkSpace")
    res = Pipeline(settings).run(tpl, load_pack(STAGE2), variants=["balanced"])
    v = res.variants["balanced"]
    prs = Presentation(v.files["pptx"])
    data = [s for s in prs.slides if any(sh.has_chart or sh.has_table for sh in s.shapes)]
    assert any(sh.has_table for s in data for sh in s.shapes)
    for s in data:
        assert any(sh.name == SOURCE_NOTE for sh in s.shapes)
    for ps in v.plan.slides:
        if ps.visual is not None:                  # заголовок слайда данных — вывод, а не одно слово
            assert len(ps.title.split()) >= 3, ps.title


def test_rounded_number_with_scale_word_is_grounded():
    """«190 тыс. ₽» при «190 060 ₽» в данных — честное округление; «191 тыс.» — уже нет."""
    from deckgen.content.grounding import ungrounded
    src = {"190060", "3562"}
    assert ungrounded("AI-сервисы — до 190 тыс. ₽", src) == []
    assert ungrounded("Итог — 3,6 тыс.", src) == []
    assert ungrounded("До 191 тыс. ₽", src) == ["191"]


def test_title_category_is_highlighted_in_palette_colors():
    """Полосы: категория из заголовка — акцентом, прочие — нейтральным цветом палитры (не выдуманным оттенком)."""
    from deckgen.composing.charts import highlight
    from deckgen.models import ChartSeries, ChartSpec, ColorRole, ColorToken, DesignSystem
    ch = ChartSpec(chart_type="bar", categories=["Сибирь", "Поволжье", "Москва"],
                   series=[ChartSeries(name="Выручка", values=[1, 2, 3])])
    d = DesignSystem.model_construct(palette=[ColorToken(name="n", hex="8E8AA3", role=ColorRole.neutral)])
    assert highlight(ch, "Москва лидирует по выручке", "5B3DF5", "FFFFFF", d) == ["8E8AA3", "8E8AA3", "5B3DF5"]
    assert highlight(ch, "Три региона дают 64% выручки", "5B3DF5", "FFFFFF", d) == []      # никто не назван
    hist = ch.model_copy(update={"chart_type": "histogram"})
    assert highlight(hist, "Москва лидирует", "5B3DF5", "FFFFFF", d) == []                 # распределение — нет
