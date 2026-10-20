"""Карточки ключевых показателей (тип визуализации из ТЗ второго этапа): задача по профилю, слайд-цифры в колоде."""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
KPI_PACK = ROOT / "data" / "content_packs" / "stage2_key_metrics"


def _table(cols, rows, source="t.csv"):
    from deckgen.analytics.profile import profile_table
    from deckgen.models import DataTable
    t = DataTable(id="t", title=cols[1], columns=cols, rows=rows, source=source)
    t.profile = profile_table(t)
    return t


def test_mixed_units_make_kpi_not_comparison():
    """Разные единицы у строк: 99,95% и 118 партнёров на одной оси не сравнить — карточки, даже без цели в тексте."""
    from deckgen.analytics.recommend import recommend
    t = _table(["Показатель", "Значение", "Единица"],
               [["Доступность", "99,95", "%"], ["NPS", "47", ""], ["Подключение", "3", "дня"], ["Партнёры", "118", ""]])
    r = recommend(t, "")
    assert r.task == "kpi" and r.options[0].chart == "kpi"
    assert any("разные единицы" in w for w in r.task_reasons)


def test_same_units_stay_comparison():
    from deckgen.analytics.recommend import recommend
    t = _table(["Регион", "Выручка, млн ₽"], [["Москва", "289"], ["Юг", "48"], ["Урал", "67"], ["Сибирь", "43"]])
    assert recommend(t, "").task == "comparison"


def test_goal_words_do_not_force_impossible_task():
    """«скоРОСТь» — не «рост», а цель «покажите рост» не делает динамикой таблицу без оси времени."""
    from deckgen.analytics.recommend import intents, recommend
    assert "trend" not in intents("скорость подключения клиентов")
    assert "trend" in intents("покажите рост выручки")
    t = _table(["Регион", "Выручка, млн ₽"], [["Москва", "289"], ["Юг", "48"], ["Урал", "67"]])
    assert recommend(t, "Покажите рост по регионам (t.csv)").task != "trend"


def test_kpi_story_keeps_values_as_in_data():
    from deckgen.analytics.story import build_story
    t = _table(["Показатель", "Значение", "Единица"],
               [["Доступность платформы", "99,95", "%"], ["NPS клиентов", "47", ""], ["Время подключения", "3", "дня"]])
    st = build_story(t, "")
    assert st.kind == "cards"
    assert st.kpis[0] == ("Доступность платформы", "99,95", "%")         # не округлено до «100»
    assert "99,95%" in st.title and "3 дня" in st.points[2]
    assert len(st.alt_titles) == 2


@pytest.fixture(scope="module")
def stage2_pack():
    from deckgen.content.pack import load_pack
    return load_pack(KPI_PACK)


def test_kpi_slide_in_outline(stage2_pack):
    from deckgen.analytics.story import data_slides, is_data_fact
    from deckgen.models import SlideKind
    o = next(x for x in data_slides(stage2_pack) if x.viz and x.viz.kind == "cards")
    assert o.kind == SlideKind.factoids and o.n_items == 4
    assert [c[0] for c in o.viz.cards] == ["99,95%", "47", "3 дня", "118"]
    facts = {f.id: f for f in stage2_pack.facts}
    assert [facts[r].value for r in o.fact_refs] == ["99,95", "47", "3", "118"]
    assert all(is_data_fact(facts[r]) for r in o.fact_refs)     # общий слайд-цифры их не заберёт


def test_kpi_cards_in_every_template(settings, templates, stage2_pack):
    """В каждом шаблоне все 4 цифры на одном слайде: карточки дизайнера, если их хватает, иначе своя сетка."""
    from pptx import Presentation

    from deckgen.pipeline.orchestrator import Pipeline
    p = Pipeline(settings)
    for tpl in templates:
        res = p.run(tpl, stage2_pack.model_copy(deep=True), ["balanced"])
        v = res.variants["balanced"]
        assert v.audit.count(__import__("deckgen.models", fromlist=["Severity"]).Severity.error) == 0
        k = next(i for i, s in enumerate(v.plan.slides) if s.title.startswith("Ключевые показатели"))
        prs = Presentation(v.files["pptx"])

        def texts(shapes):
            for sh in shapes:
                if sh.shape_type == 6:
                    yield from texts(sh.shapes)
                elif sh.has_text_frame:
                    yield sh.text_frame.text
        got = " ".join(texts(prs.slides[k].shapes)).replace(" ", " ")
        for value in ("99,95%", "47", "3 дня", "118"):
            assert value in got, f"{tpl.name}: нет «{value}» на слайде ключевых показателей"
        assert sum("99,95" in s.title for s in v.plan.slides) <= 1   # цифры не повторяются отдельным слайдом
