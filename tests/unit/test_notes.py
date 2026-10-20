"""Заметки спикера: из каркаса и материалов, без новых цифр; в .pptx и в HTML; переход — по итоговому порядку."""
from __future__ import annotations

import re

from pptx import Presentation

from deckgen.composing.notes import speaker_notes, with_transition
from deckgen.content.grounding import numbers_in, source_numbers
from deckgen.models import DeckPlan, OutlineSlide, PlannedSlide, SlideKind, TextFill, VizSpec
from deckgen.render.html import write_html
from deckgen.render.pptx_builder import build_pptx
from tests.conftest import by_name


def test_notes_are_grounded_and_complete(pack):
    f = pack.facts[0]
    o = OutlineSlide(kind=SlideKind.factoids, title="Сотрудники тратят 2,3 часа в день", message=f.text,
                     points=[f.text, "Ассистент снимает рутину с команды"], fact_refs=[f.id])
    n = speaker_notes(o, pack)
    assert "Ассистент снимает рутину с команды." in n                 # тезис целиком, а не обрезок со слайда
    assert n.count(f.text.rstrip(".")) == 1                           # мысль = факт — без повтора
    if f.source:
        assert f"(источник: {f.source})" in n
    src = source_numbers(pack) | {x for g in pack.facts if g.source for x in numbers_in(g.source)}
    assert all(x in src for x in numbers_in(n))                       # ни одной цифры не из материалов (год — из источника)

    t = pack.tables[0]
    chart = OutlineSlide(kind=SlideKind.chart, title="Рост пользователей", message="подпись", viz=VizSpec(kind="chart",
                                                                                                         data_ref=t.id))
    nc = speaker_notes(chart, pack, t)
    assert nc.startswith("Главное: Рост пользователей.") and str(t.rows[-1][1]) in nc
    assert speaker_notes(OutlineSlide(kind=SlideKind.thanks, title="Спасибо"), pack) == "Поблагодарите и предложите вопросы."


def test_transition_follows_final_order():
    assert with_transition("Главное: X.", "Дорожная карта") == "Главное: X.\nДальше: Дорожная карта."
    assert with_transition("Key point: X.", "Roadmap") == "Key point: X.\nNext: Roadmap."
    assert with_transition("Главное: X.", None) == "Главное: X."


def test_notes_written_to_pptx_and_html(parsed, pack, tmp_path):
    tm = by_name(parsed, "WorkSpace")
    t = tm.slides[0]
    title = next(s for s in t.texts if s.role.value == "title")
    mk = lambda i, text, notes: PlannedSlide(index=i, template_slide=0, layout_part=t.layout_part, kind=t.kind,
                                            title=text, notes=notes,
                                            texts=[TextFill(shape_id=title.shape_id, paragraphs=[text], role=title.role)],
                                            delete_ids=[s.shape_id for s in t.texts if s.shape_id != title.shape_id])
    plan = DeckPlan(deck_id="n", variant="balanced", template_id=tm.design.template_id, template_file=tm.design.source_file,
                    content_pack_id="p", slides=[mk(0, "Запуск ассистента", "Главное: запуск.</script>"),
                                                 mk(1, "Итоги пилота", "Главное: итоги.")])
    pptx = build_pptx(plan, tm, tmp_path / "n.pptx")
    got = [s.notes_slide.notes_text_frame.text for s in Presentation(str(pptx)).slides]
    assert got == ["Главное: запуск.</script>\nДальше: Итоги пилота.", "Главное: итоги."]
    page = write_html(pptx, plan, tm.design, tmp_path / "n.html").read_text(encoding="utf-8")
    assert "const NOTES=" in page and "Дальше: Итоги пилота." in page
    assert len(re.findall(r"</script>", page)) == 1                   # текст заметок не закрывает <script>
