"""Типографика текста, который вписал генератор: иерархия кеглей, висячие слова, длина строки, капс.

Правила — из скилла typeset (pbakaus/impeccable, Apache 2.0), переложенные со страниц интерфейса на слайды чужого
шаблона: роли текста различимы с первого взгляда, соседние кегли не слипаются, строка текста 45–75 знаков,
последнее слово абзаца не остаётся одно на строке. Эталон — слайд-образец: то, что так же устроено у дизайнера
шаблона (длинная строка в широкой рамке, капс в образце), замечанием не считается.
"""
from __future__ import annotations

import re

from ..models import CheckCategory, Finding, Severity, SlotRole
from .base import SERVICE_KINDS, AuditContext, check, finding

NBSP = chr(0xA0)
MEASURE_MAX = 75            # знаков в строке, дальше глаз теряет начало следующей строки
HIERARCHY_MIN = 1.2         # заголовок хотя бы на шаг шкалы крупнее текста
_TITLE = {SlotRole.title}
_PROSE = {SlotRole.body, SlotRole.bullets, SlotRole.subtitle}
_LETTERS = re.compile(r"[A-Za-zА-Яа-яЁё]")


def _written(sv):
    """Текстовые фигуры, которые заполнил генератор: (фигура, слот образца или None, основной прогон)."""
    for s in sv.text_shapes():
        slot = sv.ts.slot(s.id)
        if slot is None and not sv.is_new(s):
            continue
        if slot is not None and (slot.nowrap or s.text.strip() == slot.demo_text.strip()):
            continue
        runs = [r for r in s.runs if r.text.strip()]
        if runs:
            yield s, slot, max(runs, key=lambda r: len(r.text))


def _role(s, slot) -> SlotRole | None:
    if slot is not None:
        return slot.role
    return SlotRole.title if s.ph_type in ("title", "ctrTitle") else None


@check("template.type_hierarchy", CheckCategory.template,
       "Заголовок почти не крупнее текста слайда: роли не различаются с первого взгляда")
def type_hierarchy(ctx: AuditContext) -> list[Finding]:
    out = []
    for sv in ctx.slides:
        if sv.kind in SERVICE_KINDS:
            continue
        titles, prose = [], []
        for s, slot, run in _written(sv):
            role = _role(s, slot)
            (titles if role in _TITLE else prose if role in _PROSE else []).append((s, max(r.size for r in s.runs)))
        if not titles or not prose:
            continue
        ts, tsize = max(titles, key=lambda x: x[1])
        bsize = max(sz for _, sz in prose)
        tpl_t = [t.size_pt for t in sv.ts.texts if t.role in _TITLE]
        tpl_b = [t.size_pt for t in sv.ts.texts if t.role in _PROSE]
        tpl_ratio = max(tpl_t) / max(tpl_b) if tpl_t and tpl_b else HIERARCHY_MIN
        ratio = tsize / bsize if bsize else 9.0
        if ratio < HIERARCHY_MIN <= tpl_ratio:
            out.append(finding("template.type_hierarchy", sv.index,
                               f"Заголовок {tsize:g} pt почти равен тексту {bsize:g} pt (×{ratio:.2f}, в образце ×{tpl_ratio:.2f}): "
                               "сократите текст, чтобы вернуть кегли шаблона", shape=ts, ratio=round(ratio, 2),
                               template_ratio=round(tpl_ratio, 2)))
    return out


@check("layout.widow", CheckCategory.layout, "Висячее слово: последняя строка абзаца из одного короткого слова",
       fix="nbsp_widow")
def widow(ctx: AuditContext) -> list[Finding]:
    m, out = ctx.measurer, []
    if m is None or ctx.reader is None:
        return out
    for sv in ctx.slides:
        for s, slot, run in _written(sv):
            role = _role(s, slot)
            if role not in _TITLE | _PROSE:
                continue
            width = s.text_box.w * ctx.reader.slide_w_in
            for pi, para in enumerate(s.paras):
                lines = m.wrap(para.text, run.family, run.size, width, run.bold)
                if len(lines) < 2 or " " in lines[-1] or NBSP in lines[-1]:   # уже склеено неразрывным пробелом
                    continue
                last = lines[-1]
                if role in _TITLE or len(_LETTERS.findall(last)) <= 6:
                    out.append(finding("layout.widow", sv.index, f"«{last}» — одно на последней строке",
                                       shape=s, severity=Severity.warning if role in _TITLE else Severity.info,
                                       paragraph=pi, word=last))
                    break
    return out


@check("layout.measure", CheckCategory.layout, f"Строка длиннее {MEASURE_MAX} знаков в тексте из трёх строк и больше",
       fix="shorten_text")
def measure(ctx: AuditContext) -> list[Finding]:
    m, out = ctx.measurer, []
    if m is None or ctx.reader is None:
        return out
    for sv in ctx.slides:
        for s, slot, run in _written(sv):
            if _role(s, slot) not in _PROSE:
                continue
            width = s.text_box.w * ctx.reader.slide_w_in
            lines = [ln for p in s.paras for ln in m.wrap(p.text, run.family, run.size, width, run.bold)]
            full = lines[:-1]
            if len(lines) < 3 or not full:
                continue
            avg = sum(len(ln) for ln in full) / len(full)
            if avg <= MEASURE_MAX:
                continue
            if slot is not None:            # у дизайнера в той же рамке и кегле строка тоже длинная — его замысел
                per_char = m.width_in(full[0], slot.family, slot.size_pt, slot.bold) / max(1, len(full[0]))
                if per_char and width / per_char > MEASURE_MAX:
                    continue
            out.append(finding("layout.measure", sv.index,
                               f"≈{avg:.0f} знаков в строке, {len(lines)} строк: текст читается стеной", shape=s,
                               severity=Severity.info, chars_per_line=round(avg), lines=len(lines)))
    return out


@check("content.all_caps", CheckCategory.content, "Абзац набран капсом (в образце — нет)", fix="decap")
def all_caps(ctx: AuditContext) -> list[Finding]:
    out = []
    for sv in ctx.slides:
        for s, slot, run in _written(sv):
            if slot is not None and _is_caps(slot.demo_text):
                continue
            for para in s.paras:
                if _is_caps(para.text):
                    out.append(finding("content.all_caps", sv.index, f"Капс: «{para.text[:40]}»", shape=s))
                    break
    return out


def _is_caps(text: str) -> bool:
    letters = _LETTERS.findall(text)
    return len(letters) >= 8 and len(text.split()) >= 2 and all(c.isupper() for c in letters)
