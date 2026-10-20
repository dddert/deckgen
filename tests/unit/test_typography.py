"""Типографика (скилл typeset из Impeccable): иерархия кеглей, висячие слова, длина строки, капс — и их исправления.
Слайды собраны из ридерных фигур напрямую: так ширина рамки и кегль заданы точно, без зависимости от шаблона."""
from __future__ import annotations

from types import SimpleNamespace

from deckgen.audit import checks_typography as ty
from deckgen.audit.fixes import FixContext, apply_fixes
from deckgen.models import (
    Box,
    CheckCategory,
    DeckPlan,
    Finding,
    PlannedSlide,
    Severity,
    SlideKind,
    SlotRole,
    TextFill,
)
from deckgen.ooxml.reader import RPara, RRun, RShape
from deckgen.parsing.fonts import TextMeasurer

FAM = "Arial"
SLIDE_W = 13.33


def _shape(sid: str, text: str, size: float, w_in: float, y: float = 0.1) -> RShape:
    paras = [RPara(runs=[RRun(text=p, size=size, family=FAM)]) for p in text.split("\n")]
    return RShape(id=sid, name=sid, kind="sp", box=Box(x=0.05, y=y, w=w_in / SLIDE_W, h=0.2), paras=paras)


def _slot(sid, role, size, demo="Текст образца"):
    return SimpleNamespace(shape_id=sid, role=role, size_pt=size, family=FAM, bold=False, nowrap=False, demo_text=demo)


def _ctx(shapes, slots, kind="cards"):
    by_id = {s.shape_id: s for s in slots}
    ts = SimpleNamespace(texts=slots, slot=lambda sid: by_id.get(sid))
    sv = SimpleNamespace(index=0, kind=kind, ts=ts, text_shapes=lambda: shapes, is_new=lambda s: s.id not in by_id)
    return SimpleNamespace(slides=[sv], measurer=TextMeasurer(), reader=SimpleNamespace(slide_w_in=SLIDE_W))


def test_hierarchy_compares_with_template():
    shapes = [_shape("t", "Ассистент экономит время", 18, 10), _shape("b", "Резюме встречи готовится за минуту", 16, 10, 0.4)]
    slots = [_slot("t", SlotRole.title, 32), _slot("b", SlotRole.body, 16)]
    assert ty.type_hierarchy(_ctx(shapes, slots))                    # 18/16 при образце 32/16
    flat = [_slot("t", SlotRole.title, 18), _slot("b", SlotRole.body, 16)]
    assert not ty.type_hierarchy(_ctx(shapes, flat))                 # у дизайнера так же — его замысел
    assert not ty.type_hierarchy(_ctx(shapes, slots, kind="title"))   # служебные слайды не проверяем


def _widow_text(m: TextMeasurer, w_in: float) -> str:
    words = ["Команда", "сократила", "сроки", "подготовки", "отчёта", "и", "встречи", "до", "одной", "недели", "без", "потери", "качества", "работы"]
    for n in range(4, len(words) + 1):
        for tail in ("за", "год", "раз"):
            text = " ".join(words[:n] + [tail])
            lines = m.wrap(text, FAM, 16, w_in)
            if len(lines) >= 2 and lines[-1] == tail:
                return text
    raise AssertionError("не удалось подобрать текст с висячим словом")


def test_widow_found_and_fixed_with_nbsp():
    m = TextMeasurer()
    text = _widow_text(m, 4.0)
    shapes = [_shape("b", text, 16, 4.0)]
    slots = [_slot("b", SlotRole.body, 16)]
    found = ty.widow(_ctx(shapes, slots))
    assert len(found) == 1 and found[0].fix_id == "nbsp_widow"
    ps = PlannedSlide(index=0, template_slide=0, layout_part="l", kind=SlideKind.cards,
                      texts=[TextFill(shape_id="b", paragraphs=[text], role=SlotRole.body)])
    plan = DeckPlan(deck_id="d", variant="balanced", template_id="t", template_file="t", content_pack_id="p", slides=[ps])
    assert apply_fixes(plan, found, None, FixContext(tm=None, pack=None, llm=None, prompts=None))
    fixed = ps.texts[0].paragraphs[0]
    assert fixed.replace(chr(0xA0), " ") == text and fixed.count(chr(0xA0)) == 1     # текст тот же, склеен хвост
    assert not ty.widow(_ctx([_shape("b", fixed, 16, 4.0)], slots))                  # повторный аудит чист
    assert len(m.wrap(fixed, FAM, 16, 4.0)[-1].split(chr(0xA0))) == 2


def test_measure_only_when_generator_caused_it():
    long = ("Ассистент готовит резюме встречи, список задач и ответственных, напоминает о сроках и собирает отчёт "
            "для руководителя по итогам недели без ручной работы команды и лишних согласований ") * 2
    shapes = [_shape("b", long, 10, 11)]
    assert ty.measure(_ctx(shapes, [_slot("b", SlotRole.body, 24)]))     # кегль уменьшен с 24 до 10 — строка разрослась
    assert not ty.measure(_ctx(shapes, [_slot("b", SlotRole.body, 10)]))  # в образце та же рамка и кегль


def test_all_caps_and_decap():
    shapes = [_shape("t", "ИТОГИ ПИЛОТА VK ASSISTANT", 28, 10)]
    found = ty.all_caps(_ctx(shapes, [_slot("t", SlotRole.title, 28)]))
    assert found and found[0].fix_id == "decap"
    assert not ty.all_caps(_ctx(shapes, [_slot("t", SlotRole.title, 28, demo="ЗАГОЛОВОК СЛАЙДА")]))   # капс образца
    ps = PlannedSlide(index=0, template_slide=0, layout_part="l", kind=SlideKind.cards, title="ИТОГИ ПИЛОТА VK ASSISTANT",
                      texts=[TextFill(shape_id="t", paragraphs=["ИТОГИ ПИЛОТА VK ASSISTANT"], role=SlotRole.title)])
    plan = DeckPlan(deck_id="d", variant="balanced", template_id="t", template_file="t", content_pack_id="p", slides=[ps])
    f = Finding(id="0:content.all_caps:t", check_id="content.all_caps", category=CheckCategory.content, deterministic=True,
                severity=Severity.warning, slide_index=0, shape_id="t", message="", fix_id="decap")
    assert apply_fixes(plan, [f], None, FixContext(tm=None, pack=None, llm=None, prompts=None))
    assert ps.texts[0].paragraphs[0] == "Итоги пилота VK ASSISTANT" and ps.title == ps.texts[0].paragraphs[0]
