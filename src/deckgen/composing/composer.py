"""Каркас + разобранный шаблон -> DeckPlan одного варианта.

Для каждого слайда каркаса: образец (selector) -> лишние элементы удаляются, оставшиеся равномерно
перераспределяются -> тексты под слоты (writer, параллельно) -> подгонка кеглем из шкалы шаблона (fitter)
-> сокращение того, что не влезло (shorten) -> график/таблица на место примера -> картинки.
Незаполненные слоты не остаются с текстом-заглушкой: фигура удаляется (или очищается, если это подложка).
"""
from __future__ import annotations

import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from ..llm.client import LLMClient
from ..models import (Box, ContentPack, DeckPlan, DesignSystem, ImageFill, Outline, OutlineSlide, PictureRole,
                      PlannedSlide, SlideKind, SlotRole, StyleOp, TemplateModel, TemplateSlide, TextFill, TextSlot)
from ..ooxml.colors import apca_lc, best_text_color, hex_to_rgb, readable_tint
from ..parsing.fonts import TextMeasurer
from ..prompts import PromptRegistry
from ..settings import Settings
from ..analytics.story import _dedup, _key
from . import charts
from .fitter import fit, truncate_words
from .notes import speaker_notes
from .selector import select_slides
from .variants import get as get_variant
from .writer import shorten, write_slide


def compose_variant(outline: Outline, tm: TemplateModel, pack: ContentPack, variant: str, s: Settings,
                    llm: LLMClient | None, prompts: PromptRegistry | None, images, log=lambda m: None) -> DeckPlan:
    t0 = time.perf_counter()
    v = get_variant(variant)
    d = tm.design
    W, H = d.slide_w_in, d.slide_h_in
    measurer = TextMeasurer(d.font_files)
    sizes = sorted(set(d.font_sizes) | {r.size_pt for r in d.type_scale})
    slides = outline.slides
    chosen = select_slides(slides, tm, v, images.available if images else False)
    keeps = [_keep(o, t) for o, t in zip(slides, chosen)]
    for o, t in zip(slides, chosen):           # вывод в заголовке — целиком: до написания текстов, чтобы
        _pick_title(o, t, measurer, sizes, s, W, H)   # вытесненный главный вывод попал в тезисы
    deck = {"title": outline.title, "total": len(slides), "titles": [o.title for o in slides]}

    with ThreadPoolExecutor(max_workers=max(1, s.llm.max_concurrency)) as ex:
        written = list(ex.map(lambda i: write_slide(slides[i], chosen[i], keeps[i], pack, v, deck, llm, prompts,
                                                       proof=s.composing.proofread),
                              range(len(slides))))
    t_write = time.perf_counter()

    planned: list[PlannedSlide] = []
    overflow: list[list[tuple[str, str, int]]] = []
    for i, (o, t, keep, (texts, _mode)) in enumerate(zip(slides, chosen, keeps, written)):
        ps, over = _plan_slide(i, o, t, keep, texts, pack, tm, s, measurer, sizes, images, W, H)
        planned.append(ps)
        overflow.append(over)

    # сокращение непоместившегося — одним параллельным раундом
    todo = [i for i, over in enumerate(overflow) if over]
    if todo and s.composing.shorten_rounds > 0:
        with ThreadPoolExecutor(max_workers=max(1, s.llm.max_concurrency)) as ex:
            short = list(ex.map(lambda i: shorten(slides[i], overflow[i], llm, prompts), todo))
        for i, res in zip(todo, short):
            _apply_short(planned[i], chosen[i], res, dict((a, c) for a, _, c in overflow[i]), measurer, sizes, s, W, H)

    modes = {m for _, m in written}
    return DeckPlan(
        deck_id=uuid.uuid4().hex[:10], variant=variant, template_id=d.template_id, template_file=d.source_file,
        content_pack_id=pack.id, slides=planned, prompt_versions=prompts.versions() if prompts else {},
        timings={"select_write": t_write - t0, "compose": time.perf_counter() - t0},
        llm_mode="llm" if modes == {"llm"} else "offline" if modes <= {"offline"} else "mixed",
    )


def ordinal_text(n: int, demo: str) -> str:
    """Номер шага в формате образца: «01», «1.», «1)», «1»."""
    d = demo.strip()
    val = f"{n:02d}" if d.startswith("0") else str(n)
    return val + (d[-1] if d[-1:] in ".)" else "")


def _free_ordinal_ranks(t: TemplateSlide) -> dict[str, int]:
    """Номера вне карточек идут подряд от первого номера образца: дизайнерское «01 02 04» → «01 02 03»."""
    free = [x for x in t.texts if x.role == SlotRole.ordinal and x.item is None]
    vals = {x.shape_id: int(re.sub(r"\D", "", x.demo_text) or 0) for x in free}
    order = sorted(free, key=lambda x: (vals[x.shape_id], x.box.cy, x.box.cx))
    start = min(vals.values(), default=1) or 1
    return {x.shape_id: start + i for i, x in enumerate(order)}


def _keep(o: OutlineSlide, t: TemplateSlide) -> int:
    if not t.n_items:
        return 0
    want = o.n_items or len(o.points) or t.n_items
    if o.points:
        want = min(want, len(o.points))       # содержания меньше, чем элементов в макете — лишние убираем
    return max(1, min(t.n_items, want))


def _plan_slide(i: int, o: OutlineSlide, t: TemplateSlide, keep: int, texts: dict[str, list[str]], pack: ContentPack,
                tm: TemplateModel, s: Settings, m: TextMeasurer, sizes: list[float], images, W: float, H: float):
    ps = PlannedSlide(index=i, outline_index=o.index, template_slide=t.index, layout_part=t.layout_part,
                      kind=o.kind, title=o.title)
    # --- элементы: лишние удалить, оставшиеся перераспределить
    removed = [it for it in t.items if it.index >= keep]
    for it in removed:
        ps.delete_ids += it.shape_ids
    if removed and s.composing.reflow_items:
        ps.moves = _reflow(t, keep)
    # --- график / таблица
    visual_ids: set[str] = set()
    table = next((x for x in pack.tables if o.viz and x.id == o.viz.data_ref), None)
    native_cards = o.viz is not None and o.viz.kind == "cards" and o.kind != SlideKind.factoids
    if o.viz is not None and (o.viz.kind != "cards" or native_cards) and table is not None and t.visual is not None:
        va = t.visual
        remove = list(va.replace_ids)
        tpl_table = va.table_shape_id if (o.viz.kind == "table" or not charts.numeric_cols(table)) else None
        if native_cards:
            tpl_table = None
        if va.table_shape_id and tpl_table is None:
            remove.append(va.table_shape_id)
        if native_cards:
            ps.visual = _cards_visual(o, t, tm.design, va.box, remove, sizes, m)
        else:
            ps.visual = charts.make_visual(o.viz, table, tm.design, t.bg_color, t.dark, va.box, remove_ids=remove,
                                           table_shape_id=tpl_table, max_series=s.audit.chart_max_series,
                                           max_rows=s.audit.table_max_rows, max_cols=s.audit.table_max_cols,
                                           focus=f"{o.title} {o.message}")
        visual_ids = set(remove) | ({tpl_table} if tpl_table else set())
        _fit_visual(ps.visual, tm.design, sizes)
        vb = ps.visual.box
        example = va.source in ("picture", "placeholder")
        protect = {x.shape_id for x in t.texts if x.role in (SlotRole.title, SlotRole.subtitle, SlotRole.footer)}
        protect |= {p.shape_id for p in t.pictures if p.role in (PictureRole.logo, PictureRole.background)}
        for sid, b in t.shape_boxes.items():      # зона графика: подписи, выноски, линии примера не нужны
            if sid in protect or sid in visual_ids or b.area > 0.5:
                continue
            if vb.contains_point(b.cx, b.cy, pad=0.01):
                visual_ids.add(sid)
                ps.delete_ids.append(sid)
        if va.source == "picture":                # легенда примера (DAU/MAU и т.п.) описывает чужой график
            for it in t.items:
                ps.delete_ids += [x for x in it.shape_ids if x not in ps.delete_ids and x not in protect]
                visual_ids |= set(it.shape_ids)
        del example
    elif t.visual is not None and t.visual.source in ("picture", "chart"):
        ps.delete_ids += [x for x in t.visual.replace_ids if x not in ps.delete_ids]   # пример графика без данных — убрать
        visual_ids = set(t.visual.replace_ids)
    # --- тексты
    over: list[tuple[str, str, int]] = []
    said = [_key(" ".join(texts.get(x.shape_id, []) or [o.title])) for x in t.texts if x.role == SlotRole.title]
    free_rank = _free_ordinal_ranks(t)
    for slot in t.texts:
        if slot.shape_id in ps.delete_ids or slot.shape_id in visual_ids or slot.role == SlotRole.footer:
            continue
        if slot.role == SlotRole.ordinal:
            demo = slot.demo_text.strip()
            if slot.item is not None and slot.item >= keep:   # номер удалённой карточки — не оставлять сиротой
                ps.delete_ids.append(slot.shape_id)
                continue
            n = slot.item + 1 if slot.item is not None else free_rank.get(slot.shape_id, 1)
            val = ordinal_text(n, demo)
            ps.texts.append(TextFill(shape_id=slot.shape_id, paragraphs=[val], role=slot.role))
            _readable(ps, slot, slot.size_pt, tm.design)
            continue
        vals = [x for x in texts.get(slot.shape_id, []) if x is not None]
        if slot.role not in (SlotRole.title, SlotRole.number, SlotRole.ordinal) and any(x.strip() for x in vals):
            k = _key(" ".join(vals))              # уже сказано на слайде (заголовком или соседним слотом) — не повторяем:
            if any(k == w or (len(k) >= 15 and k in w) for w in said):   # абзац-дубль в третьей карточке, подпись =
                vals = []                         # заголовку
            else:
                said.append(k)
        if not any(x.strip() for x in vals):
            if slot.container and slot.item is not None and _minor_plate(t, slot):
                ps.delete_ids += _plate_with_content(t, slot)   # пустая строка-плашка в колонке — вместе с иконкой
            elif slot.container:
                ps.texts.append(TextFill(shape_id=slot.shape_id, paragraphs=[""], role=slot.role))
            else:
                ps.delete_ids.append(slot.shape_id)
                if slot.role == SlotRole.name:
                    ps.delete_ids += _avatar_near(t, slot)
            continue
        if slot.parts and len(slot.parts) > 1:
            vals = (vals + [""] * len(slot.parts))[: len(slot.parts)]
        min_scale = min(0.7, s.composing.min_font_scale) if slot.role == SlotRole.title else s.composing.min_font_scale
        if slot.role == SlotRole.title and o.viz is not None and o.viz.titles and not o.viz.title_fixed:
            # вывод в заголовке не режется: не помещается целиком — берём другой вывод из 2–3 посчитанных
            for c in _title_cands(o):
                fc = fit([c], slot, m, sizes, min_scale, W, H)
                if fc.fits:
                    vals = [c]
                    if c != o.title:              # главный вывод не теряется — первым тезисом в колонке
                        if c in o.viz.titles:
                            o.viz.title_choice = o.viz.titles.index(c)
                        o.points = _dedup([o.title] + o.points, c)
                        ps.title = c
                    break
            else:
                vals = [o.title]
        f = fit(vals, slot, m, sizes, min_scale, W, H)
        nowrap = False
        if not f.fits and slot.role == SlotRole.number:
            bare = [_bare_number(v) for v in vals]         # «2,3 ч» не влезает в кружок — число, единица есть в подписи
            fb = fit(bare, slot, m, sizes, s.composing.min_font_scale, W, H)
            if fb.fits:
                vals, f = bare, fb
            elif len("".join(vals)) <= 8:
                nowrap, f = True, fit(vals, slot.model_copy(update={"nowrap": True}), m, sizes,
                                      s.composing.min_font_scale, W, H)   # одна строка шире рамки — как «10%» в образце
        if not f.fits and slot.role == SlotRole.number and slot.parts and len(vals) > 1 and vals[1].strip():
            bare = [_bare_number(vals[0])] + vals[1:]      # цифра и подпись в одном кружке: «44 дня» → «44»,
            fb = fit(bare, slot, m, sizes, min_scale, W, H)  # смысл держит подпись и заголовок карточки
            if fb.fits or fb.height_in <= slot.box.h * H * 1.04:   # подпись шире кружка на 1–2% — лучше, чем
                vals, f = bare, replace(fb, fits=True)                     # вылет вниз
            else:                                          # подпись в две строки не влезает («Новых клиентов»):
                alone = [_bare_number(vals[0]), ""]        # в кружке одна цифра, смысл — в заголовке карточки
                fa = fit(alone, slot, m, sizes, min_scale, W, H)
                if fa.fits or fa.height_in <= slot.box.h * H * 1.04:   # одна строка шире кружка — как «10%» в образце
                    vals, f, nowrap = alone, replace(fa, fits=True), True
        if not f.fits and slot.role == SlotRole.bullets:
            while len(vals) > 1 and not f.fits:          # сначала убираем хвост списка, потом сокращаем
                vals = vals[:-1]
                f = fit(vals, slot, m, sizes, s.composing.min_font_scale, W, H)
        if f.fits and o.viz is not None and not slot.parts:
            f = _grow_text(vals, slot, f, m, sizes, W, H, _title_pt(ps, t))
        ps.texts.append(TextFill(shape_id=slot.shape_id, paragraphs=vals, size_pt=f.size_pt, role=slot.role,
                                 fit_box=_shape_box(t, slot, f.fit_box), nowrap=nowrap or slot.nowrap,
                                 text_area=_text_area(t, slot)))
        _readable(ps, slot, f.size_pt or slot.size_pt, tm.design)
        if not f.fits and not slot.parts:
            over.append((slot.shape_id, "\n".join(vals), max(8, int(f.max_chars * 0.9))))
    ps.delete_ids += _orphan_icons(t, ps.delete_ids)
    if not ps.moves:
        ps.moves = _recenter_columns(t, ps.delete_ids)
    # --- картинки
    for p in t.pictures:
        if p.role != PictureRole.photo or p.shape_id in visual_ids or p.shape_id in ps.delete_ids:
            continue
        if p.item is not None and p.item >= keep:
            continue
        got = images.get(o, (p.box.w * W) / max(1e-6, p.box.h * H), t.dark) if images else None
        if got:
            ps.images.append(ImageFill(shape_id=p.shape_id, path=got[0], source=got[1]))
        else:
            ps.delete_ids.append(p.shape_id)
        ps.delete_ids += [x for x in p.also if x not in ps.delete_ids]
    if ps.visual is not None and o.viz is not None:
        _grow_visual(ps, t, tm.design)
        _insights_panel(ps, o, t, tm.design, m, W, H)
    ps.notes = speaker_notes(o, pack, table)
    return ps, over


def _title_cands(o: OutlineSlide) -> list[str]:
    """Заголовок-вывод: главный, другие посчитанные выводы, а если узкий слот не вмещает ни один — короткий тезис
    с цифрой («Связь заметная: r = −0,63»): законченная мысль лучше обрывка «Чем больше срок внедрения»."""
    titles = [o.title] + [x for x in o.viz.titles if x != o.title]
    heads = []                                     # начало вывода до «; », « — », «: » — законченная фраза:
    for x in titles:                               # «Выручка: рост в 2,6 раза» из «…рост в 2,6 раза — с 29,2 до 75»,
        for sep in ("; ", " — ", ": "):            # «Чем больше срок внедрения, тем ниже оценка» из «…: связь, r»
            head = x.split(sep, 1)[0].strip()
            pair = bool(re.match(r"(?i)чем", head)) and " тем " in head    # «чем…, тем…» — вывод и без цифры
            dangling = re.search(r"[\d%]\s*$", head)   # «…медиана 6,3 ч, 8%» — «8%» без «дольше суток»
            if head != x and len(head.split()) >= 3 and (pair or re.search(r"\d", head)) and not dangling:
                heads.append(head)                 # «Лидер — Москва» (без цифры) — тоже нет
    heads.sort(key=len, reverse=True)              # из подходящих — самый полный
    short = sorted((p for p in o.points if re.search(r"\d", p) and len(p) <= 60 and p not in titles), key=len)
    return list(dict.fromkeys(titles + heads + short))


def _pick_title(o: OutlineSlide, t: TemplateSlide, m: TextMeasurer, sizes: list[float], s: Settings,
                W: float, H: float) -> None:
    if o.viz is None or not o.viz.titles or o.viz.title_fixed:
        return
    slot = next((x for x in t.texts if x.role == SlotRole.title), None)
    if slot is None:
        return
    min_scale = min(0.7, s.composing.min_font_scale)
    for c in _title_cands(o):
        if fit([c], slot, m, sizes, min_scale, W, H).fits:
            if c != o.title:              # главный вывод — тезисами (по частям «…; …»), повтор нового заголовка — прочь
                main = [x.strip() for x in re.split(r";\s+", o.title) if x.strip()]
                main = [x[:1].upper() + x[1:] for x in main]
                o.points = _dedup(main + o.points, c)       # части главного вывода — без повторов тезисов
                if c in o.viz.titles:
                    o.viz.title_choice = o.viz.titles.index(c)
                o.title = c
            return


def _cards_visual(o: OutlineSlide, t: TemplateSlide, d: DesignSystem, box: Box, remove: list[str],
                  sizes: list[float], m: TextMeasurer | None = None):
    """Сетка карточек ключевых показателей в зоне графика образца: цифра — акцентом шаблона, подпись — цветом
    текста, подложка — цвет текста, разбавленный фоном. Кегли — из шкалы шаблона."""
    from ..models import VisualFill
    from ..ooxml.colors import mix
    bg = t.bg_color or "FFFFFF"
    text = d.text_on_dark if t.dark else d.text_on_light
    body = d.role("body") or d.role("caption")
    fam = body.family if body else (d.fonts[0] if d.fonts else "Arial")
    primary = next((c.hex for c in d.palette if c.role.value == "primary"), None) or text
    plate = mix(text, bg, 0.94)
    accent = primary if abs(apca_lc(primary, plate)) >= 60 else (readable_tint(primary, plate, 60) or text)
    n = len(o.viz.cards)
    cols = n if n <= 4 and box.w * d.slide_w_in >= 2.2 * box.h * d.slide_h_in else min(n, 2)
    rows = -(-n // cols)
    card_h_pt = box.h * d.slide_h_in * 72 / rows
    card_w_pt = box.w * d.slide_w_in * 72 / cols
    longest = max((v for v, _ in o.viz.cards), key=len, default="0000")
    big = min(48.0, card_h_pt * 0.36)
    inner_in = (card_w_pt - 2 * card_h_pt * 0.1) / 72 * 0.92      # цифра в одну строку: «99,95%» не переносится
    if m is not None:
        while big > 14 and m.width_in(longest, fam, big, bold=True) > inner_in:
            big -= 1
    else:
        big = min(big, inner_in * 72 / (0.62 * max(3, len(longest))))
    label = min(body.size_pt if body else 12.0, big * 0.45)
    if m is not None:                         # длинное слово подписи («Сертифицированных») — без разрыва посередине
        while label > 9 and not all(m.longest_word_fits(lb, fam, label, inner_in) for _, lb in o.viz.cards):
            label -= 0.5
    return VisualFill(kind="cards", box=box, remove_ids=list(remove), data_ref=o.viz.data_ref, font_family=fam,
                      font_size=_snap(label, sizes), text_color=text, header_fill=accent, card_fill=plate,
                      cards=[list(c) for c in o.viz.cards], card_value_size=_snap(big, sizes, 14.0),
                      card_label_size=_snap(label, sizes, 9.0), source_note=o.viz.source)


def _snap(size: float, sizes: list[float], floor: float = 8.0) -> float:
    """Ближайший кегль шкалы шаблона не больше заданного (аудит: кегль вне шкалы — замечание)."""
    ok = [x for x in sizes if floor <= x <= size + 0.01]
    if ok:
        return max(ok)
    up = [x for x in sizes if x >= floor]      # мельче шкалы нельзя: ближайший кегль шкалы сверху
    return min(up) if up else size


def _fit_visual(v, d: DesignSystem, sizes: list[float]) -> None:
    """Новая рамка графика — в полях шаблона (зона образца бывает от края до края); подпись источника — кеглем шкалы."""
    sa, b = d.safe_area, v.box
    x, x2 = max(b.x, sa.x), min(b.x2, sa.x2)
    if x2 - x >= 0.2 and (x > b.x or x2 < b.x2):
        v.box = b = Box(x=x, y=b.y, w=x2 - x, h=b.h)
    y2 = min(b.y2, 0.97, sa.y2 + 0.04)          # подпись источника внизу зоны — не у самого края слайда
    if y2 - b.y >= 0.25 and y2 < b.y2:
        v.box = Box(x=b.x, y=b.y, w=b.w, h=y2 - b.y)
    if v.source_note:
        v.note_size = _snap(max(8.0, (v.font_size or 12) - 3), sizes)


PANEL_MIN_W, PANEL_MIN_H = 0.2, 0.22          # доли слайда: уже — тезисы в 1–2 слова на строку, не читаются


def _norm(s: str) -> str:
    return re.sub(r"[\W_]+", " ", s.lower()).strip()


def _captions(icon: Box, tb: Box) -> bool:
    """Текст — подпись иконки: под ней в той же колонке или справа в той же строке."""
    below = tb.x - 0.02 <= icon.cx <= tb.x2 + 0.02 and 0 <= tb.y - icon.y2 <= 0.12
    beside = 0 <= tb.x - icon.x2 <= 0.05 and tb.y - 0.02 <= icon.cy <= tb.y2 + 0.02
    return below or beside


def _orphan_icons(t: TemplateSlide, deleted: list[str]) -> list[str]:
    """Иконка, чью подпись убрали, уходит вместе с подписью: третья карточка без текста — пустая иконка на слайде.
    Разбор не всегда собирает карточку целиком (у подписи другая высота рамки). То же — подложка без текстов."""
    gone = [x.box for x in t.texts if x.shape_id in deleted and x.role != SlotRole.title]
    kept = [x.box for x in t.texts if x.shape_id not in deleted]
    out = []
    for p in t.pictures:
        if p.role != PictureRole.icon or p.shape_id in deleted:
            continue
        if any(_captions(p.box, tb) for tb in gone) and not any(_captions(p.box, tb) for tb in kept):
            out.append(p.shape_id)
    for p in t.pictures:                          # подложка карточки, все тексты которой убраны, — пустая рамка
        b = p.box
        if p.role != PictureRole.decor or p.shape_id in deleted or not 0.03 < b.area < 0.3:
            continue
        if any(b.contains_point(tb.cx, tb.cy) for tb in gone) and not any(b.contains_point(tb.cx, tb.cy) for tb in kept):
            out.append(p.shape_id)
            out += [q.shape_id for q in t.pictures if q.shape_id != p.shape_id and q.box.area < b.area
                    and b.contains_point(q.box.cx, q.box.cy)]
    return list(dict.fromkeys(out))


def _title_pt(ps: PlannedSlide, t: TemplateSlide) -> float:
    """Кегль заголовка слайда: уже подогнанный, иначе — образца с запасом на ужатие длинного вывода."""
    slot = next((x for x in t.texts if x.role == SlotRole.title), None)
    tf = next((x for x in ps.texts if slot is not None and x.shape_id == slot.shape_id), None)
    if tf is not None:
        return tf.size_pt or slot.size_pt
    return slot.size_pt * 0.8 if slot is not None else 24.0


def _grow_text(vals: list[str], slot: TextSlot, f, m: TextMeasurer, sizes: list[float], W: float, H: float,
               title_pt: float = 40.0):
    """Тезисы в большой колонке слайда данных набраны мелким кеглем демо-текста и занимают десятую часть колонки:
    кегль растёт по шкале шаблона (до 1,8×, не выше 22 pt и заметно мельче заголовка — иерархия), пока текст
    занимает не больше 85% высоты."""
    if slot.role not in (SlotRole.bullets, SlotRole.body) or slot.item is not None or slot.box.area < 0.12:
        return f
    base = f.size_pt or slot.size_pt
    if f.height_in > slot.box.h * H * 0.33:      # колонка и так заполнена
        return f
    best = f
    for size in sorted(x for x in sizes if base < x <= min(base * 1.8, 22.0, title_pt / 1.45)):
        g = fit(vals, slot.model_copy(update={"size_pt": size}), m, sizes, 1.0, W, H)
        if not g.fits or g.height_in > slot.box.h * H * 0.85:
            break
        best = replace(g, size_pt=size)
    return best


def _recenter_columns(t: TemplateSlide, deleted: list[str]) -> dict[str, Box]:
    """Ряд из 3+ одинаковых колонок (подпись + иконка), часть убрана, а разбор не собрал их в карточки:
    оставшиеся — по центру прежнего ряда с исходным шагом, а не прижаты влево с дырой справа."""
    body = [x for x in t.texts if x.role in (SlotRole.body, SlotRole.heading, SlotRole.caption)]
    for ref in body:
        row = sorted((x for x in body if abs(x.box.y - ref.box.y) < 0.02 and abs(x.box.w - ref.box.w) < 0.02),
                     key=lambda x: x.box.x)
        kept = [x for x in row if x.shape_id not in deleted]
        if len(row) < 3 or not 1 <= len(kept) < len(row):
            continue
        gap = row[1].box.x - row[0].box.x2
        total = sum(x.box.w for x in kept) + gap * (len(kept) - 1)
        x0 = (row[0].box.x + row[-1].box.x2) / 2 - total / 2
        moves: dict[str, Box] = {}
        for col in kept:
            dx = x0 - col.box.x
            ids = [col.shape_id] + [p.shape_id for p in t.pictures if p.role == PictureRole.icon
                                    and p.shape_id not in deleted and _captions(p.box, col.box)]
            for sid in ids:
                b = t.shape_boxes.get(sid)
                if b is not None and abs(dx) > 1e-4:
                    moves[sid] = b.moved(x=b.x + dx)
            x0 += col.box.w + gap
        return moves
    return {}


def _grow_visual(ps: PlannedSlide, t: TemplateSlide, d: DesignSystem) -> None:
    """График не ютится под пустой полосой: зона образца бывает ниже заголовка на четверть слайда (там стояла
    картинка-пример). Растём вверх до ближайшей оставшейся фигуры над графиком, если выигрыш заметный."""
    v = ps.visual
    if v.kind not in ("chart", "table"):
        return
    vb, sa, gap = v.box, d.safe_area, 0.03
    kept = [b for sid, b in t.shape_boxes.items()
            if sid not in ps.delete_ids and sid not in v.remove_ids and b.area < 0.5
            and not vb.contains_point(b.cx, b.cy)]
    kept += [tf.fit_box or t.shape_boxes.get(tf.shape_id) for tf in ps.texts]
    above = [b.y2 for b in kept if b is not None and b.x < vb.x2 and b.x2 > vb.x and b.cy < vb.y]
    top = max([sa.y, *above]) + gap if above else sa.y   # заголовок, заходящий в зону графика, — тоже потолок
    grow = v.kind == "chart" and vb.y - top >= 0.08      # таблица не растёт: её высота — по строкам
    if grow or (top > vb.y and vb.y2 - top >= 0.3):   # растём вверх или уходим из-под заголовка
        v.box = vb.moved(y=top, h=vb.y2 - top)


def _insights_panel(ps: PlannedSlide, o: OutlineSlide, t: TemplateSlide, d: DesignSystem, m: TextMeasurer,
                    W: float, H: float) -> None:
    """Слайд данных не должен быть «график и пустота»: тезисы, которым не нашлось слота в образце, — колонкой рядом
    с графиком. Место — свободная полоса слева или справа от графика; если график на всю ширину, он уступает треть."""
    placed = _norm(" ".join(p for tf in ps.texts for p in tf.paragraphs))
    rest = [p for p in o.points if p.strip() and _norm(p)[:40] not in placed and _norm(p) not in _norm(o.title)]
    shown = len(o.points) - len(rest)
    if not rest or shown >= 3:
        return
    v = ps.visual
    vb = v.box
    sa = d.safe_area
    gap = 0.025
    kept = [b for sid, b in t.shape_boxes.items()
            if sid not in ps.delete_ids and sid not in v.remove_ids and b.area < 0.5 and not vb.contains_point(b.cx, b.cy)]
    kept += [tf.fit_box or t.shape_boxes.get(tf.shape_id) for tf in ps.texts]
    kept = [b for b in kept if b is not None]

    def column(x0: float, x1: float) -> Box | None:
        if x1 - x0 < PANEL_MIN_W:
            return None
        top, bot = vb.y, min(vb.y2, sa.y2)
        for b in kept:
            if b.x2 <= x0 or b.x >= x1:
                continue
            if b.cy < (top + bot) / 2:
                top = max(top, b.y2 + gap)
            else:
                bot = min(bot, b.y - gap)
        return Box(x=x0, y=top, w=x1 - x0, h=bot - top) if bot - top >= PANEL_MIN_H else None

    cands = [c for c in (column(sa.x, vb.x - gap), column(vb.x2 + gap, sa.x2)) if c is not None]
    box = max(cands, key=lambda c: c.area) if cands else None
    if box is None and vb.w >= 0.55 and len(rest) >= 2:          # график на всю ширину — колонка тезисов слева
        lo, hi = max(vb.x, sa.x), min(vb.x2, sa.x2)               # зона графика образца бывает от края до края,
        bot = min(vb.y2, sa.y2)                                  # колонка и график — в полях шаблона
        pw = max(PANEL_MIN_W, (hi - lo) * 0.34)
        box = Box(x=lo, y=vb.y, w=pw - gap, h=bot - vb.y)
        v.box = Box(x=lo + pw, y=vb.y, w=hi - lo - pw, h=vb.h)
    if box is None:
        return
    body = d.role("body") or d.role("caption")
    fam = v.font_family or (body.family if body else "Arial")
    scale = sorted(set(d.font_sizes) | {r.size_pt for r in d.type_scale})
    size = _snap(max(11.0, min(18.0, (v.font_size or 12) + 2)), scale, 10.0)
    w_in, h_in = box.w * W, box.h * H

    def height(items: list[str], sz: float) -> float:
        return sum(m.height_in(x, fam, sz, w_in - sz * 1.4 / 72) + sz * 0.6 / 72 for x in items)

    items = rest[:4]
    while items and height(items, size) > h_in:
        smaller = [x for x in scale if 10.0 <= x < size]
        if smaller:
            size = max(smaller)
        else:
            items = items[:-1]
    if not items:
        return
    v.insights, v.insights_box = items, box
    v.font_size = v.font_size or size
    accent = v.header_fill
    if accent and v.text_color and abs(apca_lc(accent, t.bg_color or "FFFFFF")) < 45:
        accent = readable_tint(accent, t.bg_color or "FFFFFF", 45) or v.text_color
    v.insights_accent = accent
    v.insights_size = size


def _minor_plate(t: TemplateSlide, slot) -> bool:
    """Плашка занимает малую часть карточки (строка списка), а не является самой карточкой."""
    it = next((i for i in t.items if i.index == slot.item), None)
    box = t.shape_boxes.get(slot.shape_id)
    return it is not None and box is not None and box.area < 0.35 * it.box.area


def _plate_with_content(t: TemplateSlide, slot) -> list[str]:
    box = t.shape_boxes.get(slot.shape_id)
    out = [slot.shape_id]
    if box is None:
        return out
    text_ids = {x.shape_id for x in t.texts if x.shape_id != slot.shape_id}
    for sid, b in t.shape_boxes.items():
        if sid != slot.shape_id and sid not in text_ids and b.area < box.area and box.contains_point(b.cx, b.cy):
            out.append(sid)
    return out


def _bare_number(text: str) -> str:
    import re
    m = re.search(r"[~≈<>+\-−]?\d+(?:[.,]\d+)?", text)
    return (m.group() + ("%" if "%" in text else "")) if m else text


def _neutral(h: str) -> bool:
    r, g, b = hex_to_rgb(h)
    return max(r, g, b) - min(r, g, b) < 48       # чёрный, белый, серые — «цвет по умолчанию», а не акцент дизайнера


def _readable(ps: PlannedSlide, slot: TextSlot, size: float, d: DesignSystem) -> None:
    """Цвет текста против фона под ним (APCA). WCAG 2 считает чёрный на синем #0077FF хорошим (5.1:1),
    глаз — нет (Lc 37). Нейтральный цвет (чёрный/серый/белый) меняем на читаемый цвет текста самого шаблона.
    Акцентный цвет — решение дизайнера: крупные синие цифры на чёрном остаются, мелкий синий текст на тёмной
    карточке осветляется в том же оттенке ровно до порога читаемости."""
    if not slot.bg_color:
        return
    if slot.parts and len(slot.parts) > 1:        # «Заголовок + текст» в одной фигуре: каждую часть отдельно
        tf = next((t for t in ps.texts if t.shape_id == slot.shape_id), None)
        run = 0
        for i, part in enumerate(slot.parts):
            if tf is None or i >= len(tf.paragraphs) or not tf.paragraphs[i].strip():
                continue
            col = _readable_color(part.color, slot.bg_color, part.size_pt, part.bold, d)
            if col:
                ps.style_ops.append(StyleOp(shape_id=slot.shape_id, op="recolor", value=col, match=f"run:{run}"))
            run += 1
        return
    col = _readable_color(slot.color, slot.bg_color, size, slot.bold, d)
    if col:
        ps.style_ops.append(StyleOp(shape_id=slot.shape_id, op="recolor", value=col))


def _readable_color(color: str | None, bg: str, size: float, bold: bool, d: DesignSystem) -> str | None:
    if not color:
        return None
    floor = 45.0 if size >= 24 or (bold and size >= 18) else 55.0
    now = abs(apca_lc(color, bg))
    if now >= floor:
        return None
    if not _neutral(color):                       # акцент: мелкий текст — тот же оттенок, светлее/темнее
        return readable_tint(color, bg, floor) if size < 24 or now < 30 else None
    best = best_text_color(bg, [d.text_on_dark, d.text_on_light])
    if abs(apca_lc(best, bg)) < floor:
        best = best_text_color(bg, [d.text_on_dark, d.text_on_light, "FFFFFF", "111111"])
    return best if abs(apca_lc(best, bg)) > now + 8 else None


def _text_area(t: TemplateSlide, slot: TextSlot) -> Box | None:
    """Плашка с текстом, на которую сверху легла графика (иконка, картинка): плашку не двигаем,
    текст уводим в свободную часть внутренними полями."""
    if not (slot.container and slot.limited) or slot.shape_id not in t.shape_boxes:
        return None
    return slot.box


def _shape_box(t: TemplateSlide, slot, fb: Box | None) -> Box | None:
    """fitter возвращает рамку текста; фигуре нужна рамка с внутренними полями. Если рамку сузили
    (под текстом графика: шар на карточке, паттерн обложки) — фигуру тоже сужаем, иначе перенос строк
    и привязка по центру пойдут по старой рамке и текст снова ляжет на графику. Плашку не трогаем (_text_area)."""
    old = t.shape_boxes.get(slot.shape_id)
    tb = slot.text_box or slot.box
    if slot.container and slot.limited:
        return None
    if fb is None and (slot.box.w < tb.w - 0.005 or (slot.limited and abs(slot.box.h - tb.h) > 0.005)):
        fb = slot.box if slot.limited else slot.box.moved(h=tb.h)
    if fb is None or old is None:
        return None
    return Box(x=old.x + (fb.x - tb.x), y=old.y + (fb.y - tb.y), w=old.w + (fb.w - tb.w), h=old.h + (fb.h - tb.h))


def _avatar_near(t: TemplateSlide, slot) -> list[str]:
    """Кружок-аватар рядом с удалённым «Имя Фамилия» — пустой без фото."""
    text_ids = {x.shape_id for x in t.texts}
    pics = {p.shape_id: p for p in t.pictures}
    out = []
    for sid, b in t.shape_boxes.items():
        if sid in text_ids or (sid in pics and pics[sid].role.value in ("logo", "background")):
            continue
        if b.area < 0.012 and abs(b.cy - slot.box.cy) < max(0.04, slot.box.h) and 0 < slot.box.x - b.x2 + 0.005 < 0.08:
            out.append(sid)
    return out


def _apply_short(ps: PlannedSlide, t: TemplateSlide, res: dict[str, str], limits: dict[str, int],
                 m: TextMeasurer, sizes: list[float], s: Settings, W: float, H: float) -> None:
    slots = {x.shape_id: x for x in t.texts}
    for tf in ps.texts:
        if tf.shape_id not in res:
            continue
        slot = slots[tf.shape_id]
        new = res[tf.shape_id]
        paras = [x.strip() for x in new.split("\n") if x.strip()] if slot.role == SlotRole.bullets else [new.strip()]
        title = slot.role == SlotRole.title          # заголовку — тот же запас кегля, что при первой подгонке
        min_scale = min(0.7, s.composing.min_font_scale) if title else s.composing.min_font_scale
        f = fit(paras, slot, m, sizes, min_scale, W, H)
        lim = limits.get(tf.shape_id, slot.max_chars)
        while not f.fits and lim > 8:                    # крайний случай — обрезка по словам
            lim = int(lim * 0.85)
            cut = [truncate_words(p, max(8, lim // max(1, len(paras)))) for p in paras]
            if title and len(cut[0].split()) < 3 <= len(paras[0].split()):
                break                                    # «Чем» от целой фразы — обрывок хуже крупного заголовка
            paras = cut
            f = fit(paras, slot, m, sizes, min_scale, W, H)
        tf.paragraphs, tf.size_pt, tf.fit_box = paras, f.size_pt, _shape_box(t, slot, f.fit_box)


def _reflow(t: TemplateSlide, keep: int) -> dict[str, Box]:
    """Оставшиеся карточки ряда — по центру прежнего ряда с исходным шагом (ритм дизайнера сохраняется)."""
    kept = [it for it in t.items if it.index < keep]
    rows = {it.row for it in kept}
    moves: dict[str, Box] = {}
    if len(rows) != 1:
        return moves
    row = rows.pop()
    full = sorted((it for it in t.items if it.row == row), key=lambda it: it.col)
    mine = sorted(kept, key=lambda it: it.col)
    if len(full) <= len(mine) or len(full) < 2:
        return moves
    gap = full[1].box.x - full[0].box.x2
    span0, span1 = full[0].box.x, full[-1].box.x2
    total = sum(it.box.w for it in mine) + gap * (len(mine) - 1)
    x = (span0 + span1) / 2 - total / 2
    for it in mine:
        dx = x - it.box.x
        for rid in it.roots:
            b = t.shape_boxes.get(rid)
            if b is not None and abs(dx) > 1e-4:
                moves[rid] = b.moved(x=b.x + dx)
        x += it.box.w + gap
    return moves


def revise_data_slide(ps: PlannedSlide, o: OutlineSlide, tm: TemplateModel, pack: ContentPack, s: Settings) -> None:
    """Пользователь выбрал в UI другой вариант графика и/или вывод: меняем только график, заголовок, колонку
    тезисов и заметки. Остальной слайд (тексты, картинки, правки аудита) не трогаем — без нового анализа и модели."""
    d = tm.design
    W, H = d.slide_w_in, d.slide_h_in
    t = next(x for x in tm.slides if x.index == ps.template_slide)
    table = next((x for x in pack.tables if o.viz and x.id == o.viz.data_ref), None)
    if table is not None and t.visual is not None and o.viz.kind != "cards":
        va = t.visual
        tpl_table = va.table_shape_id if o.viz.kind == "table" else None
        remove = list(va.replace_ids) + ([va.table_shape_id] if va.table_shape_id and tpl_table is None else [])
        old = ps.visual
        ps.visual = charts.make_visual(o.viz, table, d, t.bg_color, t.dark, va.box, remove_ids=remove,
                                       table_shape_id=tpl_table, max_series=s.audit.chart_max_series,
                                       max_rows=s.audit.table_max_rows, max_cols=s.audit.table_max_cols,
                                       focus=f"{o.title} {o.message}")
        _fit_visual(ps.visual, d, sorted(set(d.font_sizes) | {r.size_pt for r in d.type_scale}))
        if old is not None:                       # что убрал composer в зоне графика — убрано и сейчас
            ps.visual.remove_ids = list(dict.fromkeys(ps.visual.remove_ids + old.remove_ids))
            if tpl_table is None and old.table_shape_id and old.table_shape_id not in ps.visual.remove_ids:
                ps.visual.remove_ids.append(old.table_shape_id)
            ps.delete_ids = [x for x in ps.delete_ids if x != tpl_table]
    m = TextMeasurer(d.font_files)
    sizes = sorted(set(d.font_sizes) | {r.size_pt for r in d.type_scale})
    tf = next((x for x in ps.texts if x.role == SlotRole.title), None)
    slot = next((x for x in t.texts if tf is not None and x.shape_id == tf.shape_id), None)
    if tf is not None and slot is not None:
        f = fit([o.title], slot, m, sizes, min(0.7, s.composing.min_font_scale), W, H)
        tf.paragraphs, tf.size_pt, tf.fit_box = [o.title], f.size_pt, _shape_box(t, slot, f.fit_box)
    ps.title = o.title
    if ps.visual is not None:
        _grow_visual(ps, t, d)
        _insights_panel(ps, o, t, d, m, W, H)
    ps.notes = speaker_notes(o, pack, table)
