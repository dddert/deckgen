"""Заметки спикера: что сказать на слайде, полными фразами.

На слайде текст ужат под слоты шаблона, а у пайплайна есть больше: мысль слайда, тезисы целиком, факты с
источниками, все значения таблицы за графиком. Заметки собираются из этого детерминированно — без вызова модели
(бюджет 5 минут не растёт) и без новых утверждений: только то, что есть в каркасе и материалах.
Переход к следующему слайду дописывается при сборке файла (`with_transition`): аудит может удалить слайд,
и только тогда известен итоговый порядок.
"""
from __future__ import annotations

from ..models import ContentPack, DataTable, OutlineSlide, SlideKind

_L = {
    "ru": {"title": "Тема", "audience": "Для кого", "open": "Представьтесь и назовите тему одной фразой.",
           "section": "Новый раздел. Скажите одной фразой, о чём он и что слушатели из него вынесут.",
           "thanks": "Поблагодарите и предложите вопросы.", "main": "Главное", "say": "Расскажите",
           "facts": "Цифры", "source": "источник", "data": "Данные графика", "next": "Дальше"},
    "en": {"title": "Topic", "audience": "Audience", "open": "Introduce yourself and state the topic in one sentence.",
           "section": "New section. Say in one sentence what it covers and what the audience will take away.",
           "thanks": "Thank the audience and invite questions.", "main": "Key point", "say": "Talk through",
           "facts": "Numbers", "source": "source", "data": "Chart data", "next": "Next"},
}
MAX_ROWS = 8


def _labels(lang: str | None) -> dict[str, str]:
    return _L["ru" if (lang or "ru").startswith("ru") else "en"]


def speaker_notes(o: OutlineSlide, pack: ContentPack, table: DataTable | None = None) -> str:
    L = _labels(pack.language)
    if o.kind == SlideKind.title:
        lines = [f"{L['title']}: {o.title}."]
        if pack.audience:
            lines.append(f"{L['audience']}: {pack.audience}.")
        return "\n".join(lines + [L["open"]])
    if o.kind == SlideKind.section:
        return f"{o.title}. {L['section']}"
    if o.kind in (SlideKind.thanks, SlideKind.qa):
        return L["thanks"]

    if o.viz is not None and o.viz.options:
        return _data_notes(o, table, L)
    lines: list[str] = []
    facts = {f.id: f for f in pack.facts}
    refs = [facts[r] for r in o.fact_refs if r in facts]
    fact_keys = {_key(f.text) for f in refs}
    # у графика мысль — заголовок-вывод («рост с 120 до 860»), а не подпись со значениями
    main = (o.title if o.viz is not None else o.message or o.title).strip()
    if main and _key(main) not in fact_keys:          # совпадает с фактом — скажется в «Цифрах», с источником
        lines.append(f"{L['main']}: {_sentence(main)}")
    seen = {_key(main), _key(o.title)}
    say = [p for p in o.points if _key(p) not in seen and _key(p) not in fact_keys]
    if say:
        lines.append(f"{L['say']}:")
        lines += [f"• {_sentence(p)}" for p in _uniq(say, seen)]
    if refs:
        lines.append(f"{L['facts']}:")
        for f in refs:
            src = f" ({L['source']}: {f.source})" if f.source else ""
            lines.append(f"• {_sentence(f.text.rstrip('. ') + src)}")
    if table is not None and table.rows and len(table.columns) >= 2:
        rows = table.rows[:MAX_ROWS]
        unit = "%" if "%" in table.columns[1] else ""
        vals = "; ".join(f"{r[0]} — {r[1]}{unit}" for r in rows if len(r) >= 2)
        more = " …" if len(table.rows) > MAX_ROWS else ""
        lines.append(f"{L['data']} ({table.columns[1]}): {vals}{more}.")
    return "\n".join(lines)


def _data_notes(o: OutlineSlide, table: DataTable | None, L: dict[str, str]) -> str:
    """Слайд с данными: вывод, что в данных, задача и почему выбран этот график — готовый текст для объяснения
    («какие данные были на входе, почему такой тип визуализации»)."""
    from ..analytics.recommend import CHART_RU, TASK_RU
    v = o.viz
    lines = [f"{L['main']}: {_sentence(o.title)}"]
    if o.points:
        lines.append(f"{L['say']}:")
        lines += [f"• {_sentence(p)}" for p in o.points]
    if table is not None and table.profile is not None:
        lines.append("Что в данных: " + "; ".join(table.profile.notes[:5]) + ".")
    if v.goal:
        g = " ".join(v.goal.split())
        g = g if len(g) <= 200 else g[:200].rsplit(" ", 1)[0] + "…"
        lines.append(f"Цель из материалов: «{g.rstrip('.')}».")
    lines.append(f"Задача: {TASK_RU.get(v.task or '', v.task or '—')}"
                 + (f" — {v.task_reasons[0]}" if v.task_reasons else "") + ".")
    lines.append("Почему такой график:")
    opts = v.alternatives or v.options
    shown = (opts[v.chosen].chart if v.alternatives and v.chosen < len(opts) else opts[0].chart) if opts else None
    for k, opt in enumerate(opts, 1):
        mark = " — на слайде" if opt.chart == shown else " — альтернатива"
        lines.append(f"{k}. {CHART_RU.get(opt.chart, opt.chart).capitalize()}{mark}: {'; '.join(opt.reasons)}.")
    other = [t for t in v.titles if _key(t) != _key(o.title)]
    if other:                                    # другие выводы по тем же данным — если вопрос уведёт в сторону
        lines.append("Другие выводы по этим данным:")
        lines += [f"• {_sentence(t)}" for t in other]
    if v.source:
        lines.append(v.source + ".")
    return "\n".join(lines)


def with_transition(notes: str | None, next_title: str | None, lang: str | None = None) -> str | None:
    """Заметки + переход к следующему слайду по итоговому порядку колоды."""
    if not next_title:
        return notes
    if lang is None:
        lang = "ru" if any("а" <= c.lower() <= "я" or c.lower() == "ё" for c in next_title) else "en"
    line = f"{_labels(lang)['next']}: {next_title.strip().rstrip('.')}."
    return f"{notes}\n{line}" if notes else line


def _sentence(text: str) -> str:
    t = " ".join(text.split())
    if not t:
        return t
    t = t[:1].upper() + t[1:]
    return t if t[-1] in ".!?…" else t + "."


def _key(text: str) -> str:
    return " ".join(text.lower().split()).rstrip(".")


def _uniq(items: list[str], seen: set[str]) -> list[str]:
    out = []
    for x in items:
        k = _key(x)
        if k and k not in seen:
            seen.add(k)
            out.append(x)
    return out
