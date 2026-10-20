"""Замечания организаторов: 2–3 графика и 2–3 вывода на датасет, наполненный слайд данных, выбор в UI."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STAGE2 = ROOT / "data" / "content_packs" / "stage2_cloud_review"


@pytest.fixture(scope="module")
def stage2_pack():
    from deckgen.content.pack import load_pack
    return load_pack(STAGE2)


def test_every_dataset_has_chart_and_title_variants(stage2_pack):
    from deckgen.analytics.story import data_slides
    from deckgen.content.grounding import source_numbers, ungrounded
    slides = [o for o in data_slides(stage2_pack) if o.viz is not None]
    assert len(slides) >= 6
    src = source_numbers(stage2_pack)
    for o in slides:
        v = o.viz
        assert 2 <= len(v.options) <= 3 and all(x.reasons for x in v.options), o.title   # рейтинг — у всех
        assert 2 <= len(v.titles) <= 3 and v.titles[0] == o.title
        if v.kind == "cards":           # карточки — свой макет: рейтинг объясняется, график не переключается
            continue
        assert 2 <= len(v.alternatives) <= 3, o.title
        kinds = [a.chart for a in v.alternatives]
        assert len(set(kinds)) == len(kinds), f"варианты повторяются: {kinds}"
        assert all(a.prepared is not None or a.table_view is not None for a in v.alternatives)
        assert v.alternatives[0].chart == v.options[0].chart          # первый — лучший по рейтингу
        assert 2 <= len(v.titles) <= 3 and v.titles[0] == o.title
        assert len({t.lower() for t in v.titles}) == len(v.titles)
        for t in v.titles + o.points:                                  # все цифры — из расчёта по данным
            assert not ungrounded(t, src), t
            assert re.search(r"\d", t), f"вывод без цифры: {t}"


def test_data_slides_have_three_or_more_observations(stage2_pack):
    from deckgen.analytics.story import data_slides
    slides = [o for o in data_slides(stage2_pack) if o.viz is not None]
    assert sum(len(o.points) >= 3 for o in slides) >= len(slides) - 1
    assert all(p[:1].isupper() for o in slides for p in o.points)


def test_alternative_charts_are_built_for_their_type(stage2_pack):
    """Не «тот же график другим типом»: медианы по группам вместо гистограммы, средние по корзинам вместо точек,
    таблица — сводка ≤ 7 строк, а не дамп."""
    from deckgen.analytics.story import data_slides
    by = {o.viz.task: o.viz for o in data_slides(stage2_pack) if o.viz is not None}
    by["trend"] = next(o.viz for o in data_slides(stage2_pack) if o.viz and o.viz.data_ref.startswith("monthly"))
    dist = {a.chart: a for a in by["distribution"].alternatives}
    assert dist["bar"].prepared.series[0].name.startswith("Медиана")
    rel = {a.chart: a for a in by["relationship"].alternatives}
    assert rel["column"].prepared.chart_type == "column" and len(rel["column"].prepared.categories) <= 5
    trend = {a.chart: a for a in by["trend"].alternatives}
    assert len(trend["table"].table_view.rows) == 7          # 24 месяца -> 7 равномерных точек с первой и последней


class _FakeLLM:
    def __init__(self, titles, points):
        self.ans = {"titles": titles, "points": points}

    def complete_json(self, messages, schema, **kw):
        return schema.model_validate(self.ans)


def test_model_insights_are_grounded(stage2_pack, settings):
    from deckgen.analytics.insights import refine
    from deckgen.analytics.story import build_story
    from deckgen.prompts import PromptRegistry
    t = next(x for x in stage2_pack.tables if "monthly" in (x.source or ""))
    st = build_story(t, stage2_pack.brief)
    llm = _FakeLLM(titles=["Выручка выросла в 2,6 раза за два года", "Выручка выросла на 999% за квартал",
                           "Средний темп роста — 4,2% в месяц"],
                   points=["Активные компании: с 1 114 до 2 610", "Прибыль выросла до 777 млн ₽", "Пик — в декабре: 75 млн ₽"])
    assert refine(st, t, llm, PromptRegistry(settings))
    assert st.title == "Выручка выросла в 2,6 раза за два года"
    assert all("999" not in x for x in [st.title, *st.alt_titles])     # выдуманная цифра — вывод отброшен
    assert all("777" not in p for p in st.points)


def test_hbar_svg_is_horizontal():
    from deckgen.models import ChartSeries, ChartSpec
    from deckgen.render.html import _svg
    ch = ChartSpec(chart_type="bar", categories=["Юг", "Центр", "Москва"],
                   series=[ChartSeries(name="млн ₽", values=[10, 50, 100], color="5B3DF5")])
    svg = _svg(ch, 300, 150)
    widths = [float(w) for w in re.findall(r"<rect [^>]*width='([\d.]+)' height='[\d.]+' fill='#5B3DF5'", svg)]
    assert widths == sorted(widths) and widths[-1] > widths[0] * 5
    ys = [float(y) for y in re.findall(r"<rect x='[\d.]+' y='([\d.]+)'", svg)]
    assert ys == sorted(ys, reverse=True)                      # первая категория — внизу, как в PowerPoint


def test_user_picks_another_chart_and_title(settings, templates, stage2_pack):
    from pptx import Presentation

    from deckgen.models import Outline
    from deckgen.pipeline.orchestrator import Pipeline
    p = Pipeline(settings)
    res = p.run(templates[0], stage2_pack.model_copy(deep=True), ["balanced"])
    v = res.variants["balanced"]
    k = next(i for i, s in enumerate(v.plan.slides) if s.visual is not None and s.visual.chart is not None
             and s.visual.chart.chart_type == "line")
    r = p.revise_viz(res.run_dir, "balanced", k, chart=1, title=1)
    ps = r.plan.slides[k]
    ov = Outline.model_validate_json((res.run_dir / "balanced" / "outline.json").read_text(encoding="utf-8"))
    o = ov.slides[ps.outline_index]
    assert ps.visual.chart.chart_type == o.viz.alternatives[1].prepared.chart_type != "line"
    assert ps.title == o.viz.titles[1] == o.title and o.viz.title_fixed
    prs = Presentation(r.files["pptx"])
    texts = " ".join(sh.text_frame.text for sh in prs.slides[k].shapes if sh.has_text_frame)
    assert o.viz.titles[1].split(":")[0] in texts
    assert "— на слайде" in prs.slides[k].notes_slide.notes_text_frame.text


def test_model_outline_keeps_each_dataset_once(stage2_pack):
    """Каркас модели: второй слайд про тот же датасет — двойник (убирается), слайд без ссылки, но про датасет, —
    получает его; забытые датасеты встают к остальным данным, до призыва к действию."""
    from deckgen.analytics.story import data_slides
    from deckgen.models import OutlineSlide, SlideKind, VizSpec
    from deckgen.planning.skeleton import merge_data
    ds = data_slides(stage2_pack)
    rev = next(d for d in ds if d.viz and d.viz.data_ref.startswith("monthly"))
    price = next(d for d in ds if d.viz and d.viz.data_ref.startswith("services"))
    model = [OutlineSlide(kind=SlideKind.title, title="Итоги"),
             OutlineSlide(kind=SlideKind.factoids, title=rev.title),                       # двойник
             OutlineSlide(kind=SlideKind.chart, title="Выручка", viz=VizSpec(data_ref=rev.viz.data_ref)),
             OutlineSlide(kind=SlideKind.chart, title="Ещё раз выручка", viz=VizSpec(data_ref=rev.viz.data_ref)),
             OutlineSlide(kind=SlideKind.cards, title=price.title),                        # без ссылки на датасет
             OutlineSlide(kind=SlideKind.cards, title="Итоги по выручке",                  # двойник по фактам
                          fact_refs=rev.fact_refs[:3]),
             OutlineSlide(kind=SlideKind.text, title="Решение совета"),
             OutlineSlide(kind=SlideKind.thanks, title="Спасибо")]
    out = merge_data(model, ds)
    refs = [s.viz.data_ref for s in out if s.viz]
    assert len(refs) == len(set(refs)) == len([d for d in ds if d.viz])
    assert sum(s.title == rev.title for s in out) == 1
    assert all(s.title != "Итоги по выручке" for s in out)
    assert [s.title for s in out][-2:] == ["Решение совета", "Спасибо"]
