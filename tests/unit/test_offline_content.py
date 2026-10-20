"""Эвристический режим (без модели): содержание слайдов без обрывков брифа и повторов.

Регрессии по разбору колод: предложения о самой презентации («Цель презентации — …», «Ключевые темы: …») шли
на слайды как содержание, одни и те же предложения повторялись на нескольких слайдах, все подписи слайда
получали одну мысль разной длины, у цифр-фактоидов пропадала цифра, а компактный вариант терял обязательные темы
и опускался ниже 10 слайдов."""
from __future__ import annotations

import re
from types import SimpleNamespace

from deckgen.composing import variants
from deckgen.composing.writer import _card_heading, _fact_number, _free_texts, _label
from deckgen.models import OutlineSlide, SlideKind, SlotRole
from deckgen.planning.skeleton import _META, _clauses, _table_caption, heuristic_outline
from tests.conftest import by_name

MUST = ["Результаты пилота у 3 клиентов", "Дорожная карта до конца 2026", "Подключение к бете"]


def _texts(o) -> list[str]:
    return [o.title] + [x for s in o.slides for x in [s.title, s.message, *s.points] if x]


def test_meta_sentences_stay_out_of_slides(parsed, pack):
    for tm in parsed.values():
        o = heuristic_outline(pack, tm, 12)
        assert not [t for t in _texts(o) if _META.match(t)], tm.design.template_id
        assert 10 <= len(o.slides) <= 15
        cards = [tuple(s.points) for s in o.slides if s.points and s.kind not in (SlideKind.agenda,)]
        assert len(cards) == len(set(cards))                       # ни один набор пунктов не повторяется


def test_must_include_topics_survive(parsed, pack):
    for name in ("VK Tech", "Education"):
        o = heuristic_outline(pack, by_name(parsed, name), 12)
        titles = [s.title.replace("\xa0", " ") for s in o.slides]
        assert all(any(m in t for t in titles) for m in MUST), (name, titles)


def test_goal_becomes_call_to_action():
    g = ("Цель презентации — убедить клиентских менеджеров предлагать ассистента текущим клиентам и получить решение "
         "о расширении беты на 20 компаний в Q4 2026.")
    assert _clauses(g) == ["Предлагать ассистента текущим клиентам",
                           "Получить решение о расширении беты на 20 компаний в Q4 2026"]


def test_fact_number_label_and_heading():
    f = SimpleNamespace(text="Время подготовки черновика письма сократилось с 12 до 4 минут", value=4, unit="минуты")
    assert _fact_number(f) == "4 мин"
    assert _label(f) == "Время подготовки черновика письма сократилось"   # без цифры — смысл влезает в подпись
    g = SimpleNamespace(text="План — расширить бету до 20 компаний к концу Q4 2026", value=20, unit="компаний")
    assert _label(g) == "План — расширить бету к концу Q4 2026"
    assert _card_heading("Пилот шёл 4 месяца у трёх клиентов") == "4 месяца"
    assert _card_heading("Мы запускаем ассистента для команд").startswith("Запускаем")


def test_free_slots_get_distinct_texts():
    def spec(sid, role, chars, item=None):
        slot = SimpleNamespace(shape_id=sid, role=role, parts=[], item=item)
        return SimpleNamespace(slot=slot, item=item, chars=chars)
    o = OutlineSlide(kind=SlideKind.cards, title="Мы запускаем ассистента",
                     message="Мы запускаем ассистента: он пишет письма и резюмирует встречи", points=["a", "b", "c"])
    sp = [spec("s1", SlotRole.subtitle, 30), spec("s2", SlotRole.caption, 60), spec("s3", SlotRole.caption, 20),
          spec("b0", SlotRole.body, 40, 0), spec("b1", SlotRole.body, 40, 1)]
    free = _free_texts(o, sp, o.points)
    assert free["s2"] == o.message                             # крупный слот — мысль слайда
    assert free["s1"] == "c"                                   # дальше — пункт, не занятый карточками
    assert "s3" not in free                                    # больше нечего — пусто, а не повтор


def test_table_caption_uses_only_source_values():
    t = SimpleNamespace(columns=["Месяц", "Активных пользователей"],
                        rows=[["Май 2026", "120"], ["Июнь 2026", "340"], ["Август 2026", "860"]], title="adoption by month")
    assert _table_caption(t) == "Май 2026 — 120; Август 2026 — 860"
    s = SimpleNamespace(columns=["Сценарий", "Доля запросов (%)"], rows=[["Черновики писем", "38"], ["Резюме встреч", "27"],
                                                                        ["Прочее", "10"]], title="usage share")
    assert _table_caption(s) == "Черновики писем — 38%; Резюме встреч — 27%"
    assert not re.search(r"[a-z]{3}", _table_caption(s))       # служебное имя файла на слайд не попадает


def test_compact_keeps_minimum_and_topics():
    sl = [OutlineSlide(kind=SlideKind.title, title="T")]
    sl += [OutlineSlide(kind=SlideKind.section, title="Тема А"), OutlineSlide(kind=SlideKind.factoids, title="Цифры")]
    sl += [OutlineSlide(kind=SlideKind.chart, title=f"График {i}") for i in range(6)]
    sl += [OutlineSlide(kind=SlideKind.section, title="Тема Б"), OutlineSlide(kind=SlideKind.cta, title="Подключение"),
           OutlineSlide(kind=SlideKind.thanks, title="Спасибо")]
    out = variants._drop_service(sl)
    titles = [s.title for s in out]
    assert len(out) >= variants.MIN_SLIDES
    assert "Подключение" in titles                             # призыв к действию не перетёрт темой разделителя
    assert "Тема А" in titles                                  # тема снятого разделителя перешла на следующий слайд


def test_selector_avoids_tiny_layout_for_long_text():
    from collections import Counter

    from deckgen.composing.selector import score
    from deckgen.composing.variants import get
    slot = lambda role, n: SimpleNamespace(role=role, max_chars=n)
    base = dict(kind=SlideKind.text, layout_photos=False, n_items=0, visual=None, pictures=[], density="medium",
                dark=False, confidence=0.5, index=0)
    tiny = SimpleNamespace(**base, text_capacity=72, texts=[slot(SlotRole.title, 28), slot(SlotRole.body, 16)])
    roomy = SimpleNamespace(**base, text_capacity=300, texts=[slot(SlotRole.title, 40), slot(SlotRole.body, 260)])
    s = OutlineSlide(kind=SlideKind.text, title="Подключение к бете", message="Предлагать ассистента текущим клиентам",
                     points=["Предлагать ассистента текущим клиентам", "Получить решение о расширении беты на 20 компаний"])
    v = get("balanced")
    assert score(roomy, s, v, Counter(), None, False, False) > score(tiny, s, v, Counter(), None, False, False) + 3
