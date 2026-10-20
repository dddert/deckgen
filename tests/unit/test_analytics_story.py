"""Аналитическая задача, рейтинг графиков и выводы (второй этап): выбор зависит от данных и цели, а не от формата."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from deckgen.analytics.ingest import make_table
from deckgen.analytics.recommend import recommend
from deckgen.analytics.story import build_story, data_slides
from deckgen.content.grounding import source_numbers, ungrounded

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = {"monthly_metrics": "line", "regions_регионы": "bar", "acquisition_channels": "doughnut",
            "support_tickets": "histogram", "client_survey": "scatter", "q4_costs_report": "column_stacked",
            "services_catalog": "table"}


@pytest.fixture(scope="module")
def stage2(tmp_path_factory):
    spec = importlib.util.spec_from_file_location("gen", ROOT / "scripts" / "make_stage2_pack.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    from deckgen.content.pack import load_pack
    return load_pack(gen.main(tmp_path_factory.mktemp("s2") / "pack"))


def test_each_dataset_gets_its_chart_with_reasons(stage2):
    for t in stage2.tables:
        rec = recommend(t, stage2.brief)
        assert rec.chart == EXPECTED[t.id], (t.id, rec.chart)
        assert 2 <= len(rec.options) <= 3 and all(o.reasons for o in rec.options)
        assert [o.score for o in rec.options] == sorted((o.score for o in rec.options), reverse=True)


def test_choice_follows_profile_without_goal(stage2):
    """Без текста цели — только профиль: время → линия, доли → кольцо, 600 значений → гистограмма."""
    by = {t.id: t for t in stage2.tables}
    assert recommend(by["monthly_metrics"], "").chart == "line"
    assert recommend(by["acquisition_channels"], "").chart == "doughnut"
    assert recommend(by["support_tickets"], "").chart == "histogram"


def test_goal_in_text_changes_the_choice():
    rows = [["Месяц", "Активные компании", "Выручка, млн ₽"]]
    rows += [[f"2025-{m:02d}", str(1000 + 40 * m + (m % 3) * 15), f"{30 + 1.3 * m + (m % 4):.1f}"] for m in range(1, 13)]
    rows += [[f"2026-{m:02d}", str(1500 + 45 * m - (m % 5) * 20), f"{46 + 1.4 * m - (m % 3):.1f}"] for m in range(1, 13)]
    t = make_table("metrics", rows)
    assert recommend(t, goal="Покажите рост выручки по месяцам").task == "trend"
    rel = recommend(t, goal="Проверьте, связана ли выручка с числом активных компаний")
    assert rel.task == "relationship" and rel.chart == "scatter"


def test_titles_are_conclusions_with_grounded_numbers(stage2):
    slides = data_slides(stage2)
    assert len(slides) == 7 and len({s.viz.data_ref for s in slides}) == 7
    src = source_numbers(stage2)
    for s in slides:
        assert any(ch.isdigit() for ch in s.title), s.title          # вывод с цифрой, а не «Продажи по месяцам»
        assert not ungrounded(s.title, src), (s.title, ungrounded(s.title, src))
        assert s.viz.source.startswith("Источник:")
    titles = {s.viz.data_ref: s.title for s in slides}
    assert "рост в 2,6 раза" in titles["monthly_metrics"]
    assert "r = −0,63" in titles["client_survey"]
    assert data_slides(stage2) and sum(f.id.startswith("d") for f in stage2.facts) == len({f.id for f in stage2.facts
                                                                                          if f.id.startswith("d")})


def test_same_dataset_same_chart_in_every_template(stage2, parsed):
    from deckgen.planning.skeleton import heuristic_outline
    seqs = []
    for tm in parsed.values():
        o = heuristic_outline(stage2.model_copy(deep=True), tm, 12)
        seqs.append([(s.viz.data_ref, s.viz.chart_type or "table") for s in o.slides if s.viz])
    assert all(x == seqs[0] for x in seqs) and len(seqs[0]) == 7


def test_histogram_keeps_every_value_and_caps_tail(stage2):
    st = build_story(next(t for t in stage2.tables if t.id == "support_tickets"), stage2.brief)
    assert st.chart.chart_type == "histogram" and sum(st.chart.series[0].values) == 600
    assert st.chart.categories[-1].startswith("≥")                    # хвост до 263 ч — в последней корзине


def test_many_categories_and_untypable():
    rows = [["Город", "Клиенты"]] + [[f"Город {chr(1040 + k)}", str(100 - k)] for k in range(15)]
    st = build_story(make_table("cities", rows), "Сравните города по числу клиентов")
    assert st.chart.chart_type == "bar" and len(st.chart.categories) == 10 and "Прочие" in st.chart.categories
    text_only = make_table("reviews", [["Отзыв", "Ответ поддержки"],
                                       ["Очень долгое внедрение и непонятная документация для администраторов",
                                        "Спасибо, передали команде документации и вернёмся с ответом на этой неделе"],
                                       ["Поддержка отвечает быстро, но не всегда по существу заданного вопроса",
                                        "Разобрались с вашим обращением, проблема была в настройках доступа к API"]])
    st = build_story(text_only, "")
    assert st.kind == "text" and st.chart is None and "не подходят для графика" in st.title


def test_deck_has_new_charts_source_and_reasons(settings, templates, stage2):
    from pptx import Presentation

    from deckgen.pipeline.orchestrator import Pipeline
    res = Pipeline(settings).run(templates[0], stage2)
    v = res.variants["balanced"]
    prs = Presentation(v.files["pptx"])
    xml = "".join(sh.chart.part.blob.decode("utf-8", "ignore") for s in prs.slides for sh in s.shapes if sh.has_chart)
    assert "<c:scatterChart>" in xml and 'c:grouping val="stacked"' in xml and "<c:doughnutChart>" in xml
    names = [sh.name for s in prs.slides for sh in s.shapes]
    assert names.count("Источник данных") >= 6
    notes = "\n".join(s.notes_slide.notes_text_frame.text for s in prs.slides if s.has_notes_slide)
    assert "Почему такой график" in notes and "— на слайде" in notes and "— альтернатива" in notes
    assert "Другие выводы по этим данным" in notes
