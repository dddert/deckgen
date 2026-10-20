"""Модель предлагает выводы по датасету: 3 заголовка с разных углов и 3–4 тезиса.

Модель не считает — она выбирает угол и формулирует по наблюдениям, которые посчитала аналитика (story.py).
Каждая цифра ответа сверяется с этими наблюдениями и самой таблицей: вывод с чужой цифрой отбрасывается целиком.
Модель недоступна или ответ не прошёл сверку — остаются эвристические выводы, слайд собирается всегда.
"""
from __future__ import annotations

import re

from pydantic import BaseModel

from ..content.grounding import numbers_in, ungrounded
from ..llm.client import ChatMessage, LLMClient, LLMError
from ..models import DataTable
from .recommend import TASK_RU
from .story import DataStory, _cap, _dedup, chart_first


class _Insights(BaseModel):
    titles: list[str]
    points: list[str]


def _sources(st: DataStory, t: DataTable) -> set[str]:
    out: set[str] = set()
    for s in [st.title, *st.alt_titles, *st.points, *(t.columns or [])]:
        out |= set(numbers_in(s))
    for r in t.rows[:2000]:
        for c in r:
            out |= set(numbers_in(str(c)))
    return out


def _clean(s: str, limit: int) -> str | None:
    s = re.sub(r"\s+", " ", s or "").strip().strip("«»\"' ").rstrip(".")
    if not s or len(s) > limit or not re.search(r"\d", s):
        return None
    return _cap(s)


def refine(st: DataStory, t: DataTable, llm: LLMClient, prompts, goal: str | None = None) -> bool:
    """Выводы модели поверх эвристики. True — модель дала хотя бы один проверенный вывод."""
    p = t.profile
    prompt = prompts.render(
        "insights", title=t.title or t.id, source=t.source or t.id, task=TASK_RU.get(st.rec.task, st.rec.task),
        goal=goal or st.rec.goal, columns=" | ".join(t.columns[:12]), rows=len(t.rows),
        observations="; ".join((p.notes if p else [])[:5]),
        statements=_dedup([st.title, *st.alt_titles, *st.points]))
    try:
        ans = llm.complete_json([ChatMessage("user", prompt)], _Insights, max_tokens=700, temperature=0.3)
    except LLMError:
        return False
    src = _sources(st, t)
    titles = [x for x in (_clean(s, 110) for s in ans.titles) if x and not ungrounded(x, src)]
    points = [x for x in (_clean(s, 90) for s in ans.points) if x and not ungrounded(x, src)]
    if not titles and not points:
        return False
    heur = [st.title, *st.alt_titles]
    if titles:
        merged = _dedup(titles + heur, nested=False)
        st.title, st.alt_titles = merged[0], merged[1:]
    if len(points) >= 2 and not st.kpis:     # у карточек тезисы — сами показатели, их не переписываем
        st.points = _dedup(points, st.title)[:4]
    chart_first(st)                          # заголовок модели — тоже про то, что нарисовано
    st.alt_titles = st.alt_titles[:2]
    st.points = st.points[:4]
    return True
