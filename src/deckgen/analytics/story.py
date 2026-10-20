"""Датасет -> слайд: данные под выбранный график и вывод в заголовке.

Для каждой таблицы: задача и рейтинг графиков (recommend.py) -> данные графика (сортировка, «Прочее», корзины
гистограммы, пары x–y без пропусков, разворот «широкой» таблицы, сводка справочника) -> вывод, посчитанный
по данным («Выручка: рост в 2,6 раза…»), а не «Выручка по месяцам». Посчитанные числа регистрируются как
производные факты (источник — «расчёт по …»): сверка цифр их пропускает, выдуманные — по-прежнему нет.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace

from ..content.grounding import numbers_in
from ..models import ChartSeries, ChartSpec, DataTable, Fact, TableSpec, VizAlt
from .profile import decimal_comma, is_missing, to_number, to_period
from .recommend import CHART_RU, TASK_RU, Recommendation, fmt_num, plural, recommend

MAX_CATEGORIES = 10
MAX_PARTS = 6
_MON = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
_MON_DAT = ["январю", "февралю", "марту", "апрелю", "маю", "июню", "июлю", "августу", "сентябрю", "октябрю", "ноябрю",
            "декабрю"]
_MON_GEN = ["январе", "феврале", "марте", "апреле", "мае", "июне", "июле", "августе", "сентябре", "октябре", "ноябре",
            "декабре"]


@dataclass
class DataStory:
    table_id: str
    rec: Recommendation
    chart: ChartSpec | None = None
    table: TableSpec | None = None
    title: str = ""
    message: str = ""
    points: list[str] = field(default_factory=list)
    facts: list[Fact] = field(default_factory=list)
    kpis: list[tuple[str, str, str]] = field(default_factory=list)   # (показатель, значение как в данных, единица)
    source: str = ""
    notes: list[str] = field(default_factory=list)      # для заметок спикера: почему такой график
    alt_titles: list[str] = field(default_factory=list)  # другие выводы по тем же данным (другой угол зрения)
    alternatives: list[VizAlt] = field(default_factory=list)   # 2–3 готовых графика по рейтингу
    off_chart: set[str] = field(default_factory=set)    # цифры показателей, которых нет на графике (рост к 2025, %)

    @property
    def kind(self) -> str:
        if self.rec.task == "none":
            return "text"
        if self.kpis and self.chart is None:
            return "cards"
        return "table" if self.table is not None else "chart"


# ----------------------------------------------------------------------------- значения

def column(t: DataTable, name: str) -> list[float | None]:
    k = t.columns.index(name)
    raw = [r[k] if k < len(r) else "" for r in t.rows]
    comma = decimal_comma([str(v) for v in raw if not is_missing(v)])
    return [to_number(v, comma) for v in raw]


def texts(t: DataTable, name: str) -> list[str]:
    k = t.columns.index(name)
    return [str(r[k]).strip() if k < len(r) else "" for r in t.rows]


def period_label(v: str) -> str:
    p = to_period(v)
    if not p:
        return v
    key, gran = p
    if gran == "month":
        y, m = key.split("-")
        return _MON[int(m) - 1] + ("" if y == "0000" else f" {y}")
    if gran == "quarter":
        y, q = key.split("-")
        return q + ("" if y == "0000" else f" {y}")
    return v


def low1(s: str) -> str:
    """Строчная первая буква, кроме аббревиатур («AI-сервисы», «VK»)."""
    return s if len(s) > 1 and s[1].isupper() else s[:1].lower() + s[1:]


def to_label(raw: str) -> str:
    """«2026-12» -> «к декабрю 2026»; «Q4 2026» -> «к Q4 2026»."""
    p = to_period(raw)
    if p and p[1] == "month":
        y, m = p[0].split("-")
        return f"к {_MON_DAT[int(m) - 1]}" + ("" if y == "0000" else f" {y}")
    return f"к {period_label(raw)}"


def bare(name: str) -> str:
    """«Выручка, млн ₽» -> «Выручка»; «Доля новых клиентов, %» -> «Доля новых клиентов»."""
    return re.sub(r"\s*(\([^)]*\)|,[^,]*)$", "", name).strip() or name


def unit_txt(u: str | None) -> str:
    return "" if not u else u if u == "%" else f" {u}"


def frac_word(share: float) -> str | None:
    for w, v in (("Половина", 50), ("Треть", 33.3), ("Четверть", 25), ("Пятая часть", 20)):
        if abs(share - v) <= 2.5:
            return w
    return None


# ----------------------------------------------------------------------------- сборка

_BUILDERS = {}          # задача -> построитель (заполняется ниже, после определений)
MAX_POINTS = 4          # тезисов на слайд данных: вывод + 3–4 посчитанных наблюдения


def _render(t: DataTable, rec: Recommendation, chart: str) -> DataStory:
    st = DataStory(table_id=t.id, rec=rec, source=f"Источник: {t.source or t.id}")
    try:
        _BUILDERS[rec.task](t, st, chart)
    except (ValueError, ZeroDivisionError, IndexError) as e:     # данные не сложились в выбранный график
        _none(t, st, chart, reason=f"не удалось построить {CHART_RU.get(chart, chart)}: {e}")
    return st


def about_chart(st: DataStory, s: str) -> bool:
    """Вывод про то, что нарисовано: первая цифра — не из показателя, которого на графике нет.
    «Поволжье растёт на 41%» над полосами выручки — заголовок не про график."""
    nums = numbers_in(s)
    return not nums or nums[0] not in st.off_chart


def chart_first(st: DataStory) -> None:
    """Заголовок и варианты — только выводы про график; остальные — тезисами."""
    titles = _dedup([st.title, *st.alt_titles], nested=False)
    good = [x for x in titles if about_chart(st, x)]
    if not good or len(good) == len(titles):
        return
    was = st.title
    st.title, st.alt_titles = good[0], good[1:]
    st.points = _dedup([x for x in titles if x not in good] + st.points, st.title)
    if st.message == was:
        st.message = st.title


def build_story(t: DataTable, text: str = "", start_id: int = 1) -> DataStory:
    rec = recommend(t, text)
    st = _render(t, rec, rec.chart)
    chart_first(st)
    st.points = [_cap(x) for x in _dedup(st.points, st.title, nested=not st.kpis)][:MAX_POINTS]   # карточки — все показатели
    st.alt_titles = [_cap(x) for x in _dedup(st.alt_titles, st.title, nested=False)][:2]
    if st.rec.task not in ("none", "kpi"):    # у карточек другой макет: рейтинг — объяснением, без переключения
        st.alternatives = alternatives(t, st)
    st.facts = [Fact(id=f"d{start_id + i}", text=x, source=f"расчёт по {t.source or t.id}")
                for i, x in enumerate(_dedup([st.title, *st.alt_titles, *st.points], nested=False)) if re.search(r"\d", x)]
    st.notes = _why(st)
    return st


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _key(s: str) -> str:
    return re.sub(r"[\W_]+", " ", s.lower()).strip()


def _dedup(items: list[str], *skip: str, nested: bool = True) -> list[str]:
    """Повторы без учёта пунктуации («Поволжье (+41%)» = «Поволжье: +41%») и вложенные: тезис, целиком
    сказанный в уже показанном (составной заголовок «Лидер — Москва…; быстрее всех растёт Поволжье»), — повтор.
    nested=False — для вариантов заголовка: короткий вариант длинного — запасной, если длинный не влезет."""
    seen, out = [_key(s) for s in skip if s.strip()], []
    for x in items:
        k = _key(x)
        if not k or any(k == o or (nested and len(k) >= 15 and k in o) for o in seen):
            continue
        seen.append(k)
        out.append(x.strip())
    return out


def alternatives(t: DataTable, st: DataStory) -> list[VizAlt]:
    """2–3 готовых варианта по рейтингу: каждый — свои данные под свой тип (столбцы — без частокола, медианы по
    группам вместо гистограммы, средние по корзинам вместо рассеяния), таблица — компактная сводка, а не дамп."""
    out: list[VizAlt] = []
    for k, opt in enumerate(st.rec.options):
        if k == 0:
            alt = _alt_from(st, opt.chart)
        elif opt.chart in ("table", "table_full"):
            alt = _alt_table(t, st, opt.chart)
        else:
            other = _render(t, replace(st.rec, options=list(st.rec.options)), opt.chart)   # _none меняет задачу копии
            alt = None if other.rec.task == "none" else _alt_from(other, opt.chart)
        if alt is None:
            continue
        alt.score, alt.reasons = opt.score, list(opt.reasons)
        alt.label = CHART_RU.get(opt.chart, opt.chart).capitalize()
        if any(_same(alt, a) for a in out):
            continue
        out.append(alt)
    return out


def _same(a: VizAlt, b: VizAlt) -> bool:
    if a.prepared is not None and b.prepared is not None:
        return a.prepared.chart_type == b.prepared.chart_type and a.prepared.categories == b.prepared.categories
    return a.prepared is None and b.prepared is None and a.table_view == b.table_view


def _alt_from(st: DataStory, chart: str) -> VizAlt | None:
    if st.chart is not None:
        return VizAlt(chart=chart, prepared=st.chart.model_copy(deep=True))
    if st.table is not None:
        return VizAlt(chart=chart, table_view=st.table.model_copy(deep=True))
    if st.rec.task == "kpi" and st.points:          # карточки — тезисы-цифры; на слайде они идут в слоты
        return VizAlt(chart=chart, table_view=TableSpec(columns=["Показатель", "Значение"],
                                                        rows=[p.split(": ", 1) for p in st.points if ": " in p][:7]))
    return None


def _alt_table(t: DataTable, st: DataStory, chart: str, max_rows: int = 7, max_cols: int = 5) -> VizAlt | None:
    """Таблица-вариант: сводка того же, что на графике (≤ 7 строк), или первые строки полной таблицы."""
    if chart == "table_full" or st.chart is None:
        cols = t.columns[:max_cols]
        rows = [[_cell(r[i]) if i < len(r) else "" for i in range(len(cols))] for r in t.rows[:max_rows]]
        return VizAlt(chart=chart, table_view=TableSpec(columns=cols, rows=rows))
    ch = st.chart
    if ch.chart_type == "scatter":
        return None
    p = t.profile
    if st.rec.task == "comparison" and p and len(p.measures) > 1:     # все показатели категорий, по убыванию главного
        cat = st.rec.dimension or t.columns[0]
        ms = ([m for m in st.rec.measures if m in p.measures] + [m for m in p.measures if m not in st.rec.measures])
        ms = ms[: max_cols - 1]
        vals = {m: column(t, m) for m in ms}
        order = sorted(range(len(t.rows)), key=lambda i: -(vals[ms[0]][i] or 0))[:max_rows]
        names = texts(t, cat)
        return VizAlt(chart=chart, table_view=TableSpec(
            columns=[cat] + ms, rows=[[names[i]] + [fmt_num(vals[m][i]) for m in ms] for i in order]))
    cats = list(ch.categories)
    series = ch.series[: max_cols - 1]
    idx = list(range(len(cats)))
    if ch.chart_type == "bar":                       # у полос порядок перевёрнут — в таблице сверху крупное
        idx.reverse()
    if len(idx) > max_rows:                          # длинный ряд: равномерная выборка с первой и последней точкой
        step = (len(idx) - 1) / (max_rows - 1)
        idx = [idx[round(k * step)] for k in range(max_rows)]
    head = "Период" if (p and p.periods_in_header and not p.time_axis) else         (ch.x_title or st.rec.dimension or "").strip() or "Категория"
    return VizAlt(chart=chart, table_view=TableSpec(
        columns=[head] + [s.name for s in series],
        rows=[[str(cats[i])] + [fmt_num(s.values[i]) if i < len(s.values) else "" for s in series] for i in idx]))


def _cell(v) -> str:
    if is_missing(v):
        return ""
    n = to_number(v, decimal_comma([str(v)]))
    return fmt_num(n) if n is not None and re.fullmatch(r"-?\d+[.,]\d+", str(v).strip()) else str(v)


def is_data_fact(f: Fact) -> bool:
    """Факт из датасета (посчитанный или значение показателя) — живёт на слайде данных, не в общих слайдах."""
    return (f.source or "").startswith(("расчёт по", "данные "))


def data_slides(pack, llm=None, prompts=None, log=lambda m: None) -> list:
    """Датасеты пакета -> слайды каркаса (в порядке упоминания в брифе). Производные факты добавляются в пакет —
    их видит модель в промпте каркаса и пропускает сверка цифр. Повторный вызов ничего не дублирует.
    С моделью: агент insights предлагает выводы с разных углов (параллельно по датасетам), цифры сверяются."""
    from ..models import OutlineSlide, SlideKind, VizSpec
    if any(f.id.startswith("d") and is_data_fact(f) for f in pack.facts):
        pack.facts = [f for f in pack.facts if not is_data_fact(f)]
    text = pack.brief or pack.source_text
    out, start = [], 1
    from .profile import profile_table
    for t in pack.tables:
        if t.profile is None:                   # таблица, собранная не загрузчиком (из текста моделью, из теста)
            t.profile = profile_table(t)
    stories = [build_story(t, text) for t in pack.tables]
    by_llm = [False] * len(stories)
    if llm is not None and prompts is not None and stories:
        from concurrent.futures import ThreadPoolExecutor

        from .insights import refine
        todo = [i for i, st in enumerate(stories) if st.rec.task != "none"]
        with ThreadPoolExecutor(max_workers=max(1, min(8, len(todo)))) as ex:
            for i, ok in zip(todo, ex.map(lambda i: refine(stories[i], pack.tables[i], llm, prompts), todo)):
                by_llm[i] = ok
        log(f"insights: модель предложила выводы для {sum(by_llm)} из {len(todo)} датасетов")
    for t, st, ok in zip(pack.tables, stories, by_llm):
        src = f"расчёт по {t.source or t.id}"
        kpi = [Fact(id=f"d{start + i}", text=f"{n}: {v}{_glue(u)}", value=v, unit=u or None,
                    source=f"данные {t.source or t.id}")
               for i, (n, v, u) in enumerate(st.kpis)]           # карточка = цифра факта + подпись без цифры
        rest = [x for x in _dedup([st.title, *st.alt_titles, *st.points], nested=False) if re.search(r"\d", x)
                and x not in {f.text for f in kpi}]
        st.facts = kpi + [Fact(id=f"d{start + len(kpi) + i}", text=x, source=src) for i, x in enumerate(rest)]
        start += len(st.facts)
        pack.facts += st.facts
        pos = text.find(st.rec.goal) if st.rec.goal else -1
        if st.kind == "text":
            o = OutlineSlide(kind=SlideKind.text, title=st.title, message=st.message, points=st.points)
        elif st.kind == "cards":
            viz = VizSpec(kind="cards", data_ref=t.id, task=st.rec.task, task_reasons=st.rec.task_reasons,
                          goal=st.rec.goal, options=st.rec.options, source=st.source,
                          cards=[[f"{v}{_glue(u)}", n] for n, v, u in st.kpis],
                          titles=[st.title, *st.alt_titles], insights_source="llm" if ok else "heuristic")
            o = OutlineSlide(kind=SlideKind.factoids, title=st.title, message=st.message, points=st.points,
                             n_items=len(st.kpis), fact_refs=[f.id for f in st.facts[: len(st.kpis)]], viz=viz)
        else:
            viz = VizSpec(kind="table" if st.kind == "table" else "chart", data_ref=t.id,
                          chart_type=st.chart.chart_type if st.chart else None, task=st.rec.task,
                          task_reasons=st.rec.task_reasons, goal=st.rec.goal, options=st.rec.options,
                          prepared=st.chart, table_view=st.table, source=st.source,
                          alternatives=st.alternatives, titles=[st.title, *st.alt_titles],
                          insights_source="llm" if ok else "heuristic")
            o = OutlineSlide(kind=SlideKind.table if st.kind == "table" else SlideKind.chart, title=st.title,
                             message=st.message, points=st.points, fact_refs=[f.id for f in st.facts], viz=viz)
        out.append((pos if pos >= 0 else 10 ** 6, len(out), o))
    return [o for _, _, o in sorted(out, key=lambda x: (x[0], x[1]))]


def _why(st: DataStory) -> list[str]:
    r = st.rec
    out = [f"Задача: {TASK_RU.get(r.task, r.task)} — " + "; ".join(r.task_reasons[:2]) + "."]
    for k, o in enumerate(r.options, 1):
        out.append(f"{k}. {CHART_RU.get(o.chart, o.chart).capitalize()} ({o.score:g}): " + "; ".join(o.reasons) + ".")
    out += [n[:1].upper() + n[1:] + "." for n in r.notes]
    return out


def _trend(t: DataTable, st: DataStory, chart: str) -> None:
    p = t.profile
    if p.periods_in_header and not p.time_axis:
        return _wide(t, st, chart)
    keys = [to_period(v) for v in texts(t, p.time_axis)]
    order = sorted(range(len(t.rows)), key=lambda i: keys[i][0] if keys[i] else "")
    labels = [period_label(texts(t, p.time_axis)[i]) for i in order]
    ms = st.rec.measures or p.measures[:1]
    series = []
    for m in ms:
        vals = column(t, m)
        series.append(ChartSeries(name=m, values=[vals[i] or 0.0 for i in order]))
    ct = chart if chart in ("line", "column", "area") else "line"
    st.chart = ChartSpec(chart_type=ct, categories=labels, series=series, x_title=None,
                         y_title=_unit_of(p, ms[0]) or ms[0], legend=len(series) > 1, data_labels=len(labels) <= 12)
    main = series[0].values
    first, last = main[0], main[-1]
    name = bare(ms[0])
    unit = unit_txt(_unit_of(p, ms[0]))
    end = to_label(texts(t, p.time_axis)[order[-1]])
    if first and last / first >= 1.95:
        st.title = f"{name}: рост в {fmt_num(last / first, 1)} раза — с {fmt_num(first)} до {fmt_num(last)}{unit} {end}"
    elif first:
        ch = (last / first - 1) * 100
        word = "рост" if ch >= 0 else "снижение"
        st.title = f"{name}: {word} на {fmt_num(abs(ch), 0)}% — с {fmt_num(first)} до {fmt_num(last)}{unit} {end}"
    st.message = st.title
    dips = _dips(texts(t, p.time_axis), column(t, ms[0]), order)
    if dips:
        st.points.append("Сезонные провалы — в " + " и ".join(dips))
    for other in [m for m in p.measures if m not in ms][:1]:
        ov = column(t, other)
        a, b = ov[order[0]], ov[order[-1]]
        if a and b:
            st.points.append(f"{bare(other)}: с {fmt_num(a)} до {fmt_num(b)}{unit_txt(_unit_of(p, other))} "
                             f"({'+' if b >= a else '−'}{fmt_num(abs(b / a - 1) * 100, 0)}%)")
    peak = max(range(len(main)), key=lambda i: main[i])
    if peak != len(main) - 1:
        st.points.append(f"Пик — {labels[peak]}: {fmt_num(main[peak])}{unit}")
    # ещё три угла зрения на тот же ряд: средний темп, год к году, лучший шаг
    n = len(main)
    gran = p.time_granularity or ""
    per = {"month": "в месяц", "quarter": "в квартал", "year": "в год", "day": "в день"}.get(gran, "за период")
    if first and first > 0 and last > 0 and n >= 3:
        avg = ((last / first) ** (1 / (n - 1)) - 1) * 100
        if abs(avg) >= 0.1:
            st.points.append(f"Средний темп — {'+' if avg >= 0 else '−'}{fmt_num(abs(avg), 1)}% {per}")
            st.alt_titles.append(f"{name} {'растёт' if avg >= 0 else 'снижается'} в среднем на {fmt_num(abs(avg), 1)}% "
                                 f"{per}: {fmt_num(first)} → {fmt_num(last)}{unit}")
    lag = {"month": 12, "quarter": 4}.get(gran)
    if lag and n > lag and main[-1 - lag]:
        yoy = (main[-1] / main[-1 - lag] - 1) * 100
        st.points.append(f"{labels[-1]} к {labels[-1 - lag]}: {'+' if yoy >= 0 else '−'}{fmt_num(abs(yoy), 0)}%")
        st.alt_titles.append(f"{name}: {'+' if yoy >= 0 else '−'}{fmt_num(abs(yoy), 0)}% год к году — "
                             f"{fmt_num(main[-1 - lag])} → {fmt_num(main[-1])}{unit} ({labels[-1]})")
    steps = [(i, main[i] - main[i - 1]) for i in range(1, n)]
    if steps:
        bi, bd = max(steps, key=lambda x: x[1])
        if bd > 0:
            st.points.append(f"Самый сильный рост — {labels[bi]}: +{fmt_num(bd)}{unit} за {per.split()[-1]}")
    for other in [m for m in p.measures if m not in ms][:1]:
        ov = column(t, other)
        a, b = ov[order[0]], ov[order[-1]]
        if a and b:
            st.alt_titles.append(f"{bare(other)}: {'рост' if b >= a else 'снижение'} на {fmt_num(abs(b / a - 1) * 100, 0)}% — "
                                 f"с {fmt_num(a)} до {fmt_num(b)}{unit_txt(_unit_of(p, other))} {end}")


def _dips(raw: list[str], vals: list[float | None], order: list[int]) -> list[str]:
    """Месяцы, где значение ниже предыдущего больше чем на 2%, если провал повторяется в разные годы."""
    seen: dict[int, int] = {}
    for a, b in zip(order, order[1:]):
        pb = to_period(raw[b])
        if not pb or pb[1] != "month" or vals[a] is None or vals[b] is None:
            continue
        if vals[b] < vals[a] * 0.98:
            m = int(pb[0].split("-")[1])
            seen[m] = seen.get(m, 0) + 1
    years = len({to_period(raw[i])[0][:4] for i in order if to_period(raw[i])})
    rep = sorted(m for m, c in seen.items() if c >= 2 or (years == 1 and c >= 1))
    return [_MON_GEN[m - 1] for m in rep][:3]


def _unit_word(p, name: str) -> str:
    """Единица для текста; шкала («0–10», «1–5») — не единица: «8,4 0–10» читается как ошибка."""
    u = _unit_of(p, name)
    return "" if not u or re.search(r"\d", u) else unit_txt(u)


def _unit_of(p, name: str) -> str | None:
    c = next((c for c in p.columns if c.name == name), None)
    return c.unit if c else None


def _wide(t: DataTable, st: DataStory, chart: str) -> None:
    """Статьи × периоды («Статья | Q1 | Q2…»): периоды по горизонтали, статьи — слои накопительных столбцов."""
    p = t.profile
    cat = st.rec.dimension or t.columns[0]
    names = texts(t, cat)
    per = p.periods_in_header
    rows = [(n, [column(t, h)[i] or 0.0 for h in per]) for i, n in enumerate(names)]
    rows.sort(key=lambda r: -sum(r[1]))
    if len(rows) > MAX_PARTS:
        rest = [sum(v[k] for _, v in rows[MAX_PARTS - 1:]) for k in range(len(per))]
        rows = rows[: MAX_PARTS - 1] + [("Прочее", rest)]
    ct = "column_stacked" if chart in ("column_stacked", "table") else chart if chart in ("line", "column") else "column_stacked"
    unit = t.unit or _unit_of(p, per[0])
    st.chart = ChartSpec(chart_type=ct, categories=per, series=[ChartSeries(name=n, values=v) for n, v in rows],
                         y_title=unit, legend=True, data_labels=len(per) * len(rows) <= 24)
    totals = [sum(v[k] for _, v in rows) for k in range(len(per))]
    noun = bare(t.title).split(" по ")[0] if t.title else "Итог"
    u = unit_txt(unit)
    ch = (totals[-1] / totals[0] - 1) * 100 if totals[0] else 0
    jumps = [(n, (v[-1] / v[-2] - 1) * 100) for n, v in rows if len(v) >= 2 and v[-2]]
    top_jump = max(jumps, key=lambda x: x[1]) if jumps else None
    st.title = f"{noun}: {'+' if ch >= 0 else '−'}{fmt_num(abs(ch), 0)}% с {per[0]} по {per[-1]}"
    if top_jump and top_jump[1] >= 15:
        st.title += f"; {low1(top_jump[0])} в {per[-1]} — +{fmt_num(top_jump[1], 0)}%"
    st.message = f"Итог: {fmt_num(totals[0])} → {fmt_num(totals[-1])}{u}"
    big = rows[0]
    st.points = [st.message, f"Крупнейшая статья — {low1(big[0])} ({fmt_num(big[1][-1] / totals[-1] * 100, 0)}% "
                             f"в {per[-1]})" if totals[-1] else ""]
    st.points = [x for x in st.points if x]
    if totals[-1] and len(per) >= 2:
        share = big[1][-1] / totals[-1] * 100
        st.alt_titles.append(f"{big[0]} — крупнейшая статья: {fmt_num(share, 0)}% в {per[-1]} "
                             f"({fmt_num(big[1][-1])}{u})")
        if totals[-2]:
            q = (totals[-1] / totals[-2] - 1) * 100
            st.points.append(f"{per[-1]} к {per[-2]}: {'+' if q >= 0 else '−'}{fmt_num(abs(q), 0)}%")
    if top_jump and top_jump[1] >= 5:
        st.points.append(f"Быстрее всех растёт {low1(top_jump[0])}: +{fmt_num(top_jump[1], 0)}% в {per[-1]}")
        st.alt_titles.append(f"{top_jump[0]} — самый быстрый рост: +{fmt_num(top_jump[1], 0)}% в {per[-1]}")
    falls = [(n_, d) for n_, d in jumps if d < 0]
    if falls:
        n_, d = min(falls, key=lambda x: x[1])
        st.points.append(f"Сократилась статья «{low1(n_)}»: −{fmt_num(abs(d), 0)}% в {per[-1]}")


def _composition(t: DataTable, st: DataStory, chart: str) -> None:
    p = t.profile
    if p.periods_in_header:
        return _wide(t, st, chart)
    cat = st.rec.dimension or t.columns[0]
    m = (p.shares or st.rec.measures or p.measures)[0]
    pairs = [(n, v or 0.0) for n, v in zip(texts(t, cat), column(t, m))]
    pairs.sort(key=lambda x: -x[1])
    other = [x for x in pairs if re.fullmatch(r"проч\w*|друг\w*|остальн\w*", x[0].lower())]
    pairs = [x for x in pairs if x not in other] + other
    if len(pairs) > MAX_PARTS:
        pairs = pairs[: MAX_PARTS - 1] + [("Прочее", sum(v for _, v in pairs[MAX_PARTS - 1:]))]
    ct = chart if chart in ("doughnut", "pie", "bar") else "doughnut"
    if ct == "bar":
        pairs = list(reversed(pairs))                  # у полос PowerPoint первая категория — внизу
    total = sum(v for _, v in pairs) or 1
    pct = p.shares and abs(total - 100) <= 5
    st.chart = ChartSpec(chart_type=ct, categories=[n for n, _ in pairs], series=[ChartSeries(name=m, values=[v for _, v in pairs])],
                         legend=ct != "bar", data_labels=True, number_format='0"%"' if pct else "General")
    top_n, top_v = max(pairs, key=lambda x: x[1])
    share = top_v / total * 100
    obj = bare(m)
    obj = re.sub(r"^доля\s+", "", obj, flags=re.I)
    fw = frac_word(share)
    st.title = (f"{top_n} — {fw.lower()} {obj} ({fmt_num(share, 0)}%)" if fw
                else f"{top_n} — {fmt_num(share, 0)}% {obj}")
    srt = sorted(pairs, key=lambda x: -x[1])
    st.message = st.title
    if len(srt) >= 2:
        two = (srt[0][1] + srt[1][1]) / total * 100
        st.points.append(f"Два крупнейших — {fmt_num(two, 0)}%: {low1(srt[0][0])}, {low1(srt[1][0])}")
    small = [n for n, v in srt if v / total * 100 < 10]
    if small:
        st.points.append(f"Меньше 10% — {', '.join(low1(x) for x in small[:3])}")
    if len(srt) >= 2:
        st.alt_titles.append(f"Два крупнейших — {fmt_num(two, 0)}% {obj}: {low1(srt[0][0])}, {low1(srt[1][0])}")
        gap = srt[0][1] / srt[1][1] if srt[1][1] else None
        if gap and gap >= 1.15:
            st.points.append(f"{srt[0][0]} больше второй доли в {fmt_num(gap, 1)} раза")
    named = [x for x in srt if not re.fullmatch(r"проч\w*|друг\w*|остальн\w*", x[0].lower())]
    if len(named) >= 3:
        lo_n, lo_v = named[-1]
        st.points.append(f"Наименьшая доля — {low1(lo_n)}: {fmt_num(lo_v / total * 100, 0)}%")
        st.alt_titles.append(f"На {low1(lo_n)} приходится только {fmt_num(lo_v / total * 100, 0)}% {obj}")

def _comparison(t: DataTable, st: DataStory, chart: str) -> None:
    p = t.profile
    cat = st.rec.dimension or t.columns[0]
    m = (st.rec.measures or p.measures)[0]
    pairs = sorted(((n, v or 0.0) for n, v in zip(texts(t, cat), column(t, m))), key=lambda x: -x[1])
    total = sum(v for _, v in pairs) or 1
    if len(pairs) > MAX_CATEGORIES:
        pairs = pairs[: MAX_CATEGORIES - 1] + [("Прочие", sum(v for _, v in pairs[MAX_CATEGORIES - 1:]))]
    ct = chart if chart in ("bar", "column") else "bar"
    shown = list(reversed(pairs)) if ct == "bar" else pairs
    unit = _unit_of(p, m)
    st.chart = ChartSpec(chart_type=ct, categories=[n for n, _ in shown], series=[ChartSeries(name=m, values=[v for _, v in shown])],
                         y_title=unit or m, x_title=None, legend=False, data_labels=True)
    lead, lv = pairs[0]
    share = lv / total * 100
    st.title = f"Лидер — {lead}: {fmt_num(lv)}{unit_txt(unit)}, {fmt_num(share, 0)}% от суммы"
    growth = next((c for c in p.measures if re.search(r"рост|прирост|динамик|изменени", c, re.I) and c != m), None)
    if growth:
        gv = list(zip(texts(t, cat), column(t, growth)))
        gv = [(n, v) for n, v in gv if v is not None]
        fast = max(gv, key=lambda x: x[1])
        drawn = {n for v in column(t, m) if v is not None for n in numbers_in(fmt_num(v))}
        drawn |= {n for _, v in pairs for n in numbers_in(fmt_num(v / total * 100, 0))}
        st.off_chart = {n for _, v in gv for f in (fmt_num(v, 0), fmt_num(v)) for n in numbers_in(f)} - drawn
        st.title += f"; быстрее всех растёт {fast[0]} (+{fmt_num(fast[1], 0)}%)"
        slow = min(gv, key=lambda x: x[1])
        st.points.append(f"Медленнее всех — {slow[0]}: +{fmt_num(slow[1], 0)}%")
    top3 = sum(v for _, v in pairs[:3]) / total * 100 if len(pairs) > 3 else None
    if top3:
        st.points.insert(0, f"Три первых — {fmt_num(top3, 0)}% от суммы")
        st.alt_titles.append(f"Три первых — {fmt_num(top3, 0)}% от суммы: {', '.join(n for n, _ in pairs[:3])}")
    if growth:
        st.alt_titles.append(f"Быстрее всех растёт {fast[0]}: +{fmt_num(fast[1], 0)}%")
    real = [x for x in pairs if x[0] != "Прочие"]
    if len(real) >= 2 and real[-1][1] > 0:
        gap = real[0][1] / real[-1][1]
        if gap >= 1.5:
            st.points.append(f"{lead} больше, чем {real[-1][0]}, в {fmt_num(gap, 1)} раза")
            st.alt_titles.append(f"Разрыв в {fmt_num(gap, 1)} раза: {lead} — {fmt_num(lv)}{unit_txt(unit)}, "
                                 f"{real[-1][0]} — {fmt_num(real[-1][1])}{unit_txt(unit)}")
    avg = total / len(pairs)
    above = sum(1 for _, v in pairs if v > avg)
    st.points.append(f"Выше среднего ({fmt_num(avg)}{unit_txt(unit)}) — {above} из {len(pairs)}")
    st.message = st.title


def _distribution(t: DataTable, st: DataStory, chart: str) -> None:
    p = t.profile
    m = (st.rec.measures or p.measures)[0]
    xs = sorted(v for v in column(t, m) if v is not None)
    if len(xs) < 5:
        raise ValueError("слишком мало значений")
    n = len(xs)
    q = lambda f: xs[min(n - 1, max(0, int(round(f * (n - 1)))))]   # noqa: E731
    q1, med, q3 = q(0.25), q(0.5), q(0.75)
    cap = min(xs[-1], q3 + 3 * (q3 - q1)) if q3 > q1 else xs[-1]
    lo = min(0.0, xs[0]) if xs[0] >= 0 and xs[0] < cap * 0.2 else xs[0]
    width = _nice((cap - lo) / 10)
    edges = [lo + k * width for k in range(int(math.ceil((cap - lo) / width)) + 1)]
    counts = [0] * len(edges)
    for x in xs:
        k = min(len(edges) - 1, int((x - lo) // width))
        counts[k] += 1
    labels = [f"{fmt_num(a)}–{fmt_num(a + width)}" for a in edges[:-1]] + [f"≥ {fmt_num(edges[-1])}"]
    if counts[-1] == 0:
        labels, counts = labels[:-1], counts[:-1]
    unit = _unit_of(p, m)
    st.chart = ChartSpec(chart_type="histogram", categories=labels, series=[ChartSeries(name="Количество", values=[float(c) for c in counts])],
                         x_title=m, y_title="Количество", legend=False, data_labels=len(labels) <= 14)
    thr, thr_word = (24, "дольше суток") if (unit or "").strip() in ("ч", "час", "часов") else \
        (30, "дольше месяца") if re.match(r"дн", unit or "") else (q(0.9), f"больше {fmt_num(q(0.9))}{unit_txt(unit)}")
    over = sum(1 for x in xs if x > thr) / n * 100
    st.title = f"{bare(m)}: медиана {fmt_num(med)}{unit_txt(unit)}, {fmt_num(over, 0)}% — {thr_word}"
    st.message = st.title
    st.points = [f"Половина значений — от {fmt_num(q1)} до {fmt_num(q3)}{unit_txt(unit)}"]
    p_col = next((c for c in p.columns if c.name == m), None)
    if not (p_col and p_col.outliers):
        st.points.append(f"Максимум — {fmt_num(xs[-1])}{unit_txt(unit)}")
    cats = [c for c in p.columns if c.kind == "category"]
    if cats:
        groups: dict[str, list[float]] = {}
        for g, v in zip(texts(t, cats[0].name), column(t, m)):
            if v is not None:
                groups.setdefault(g, []).append(v)
        meds = {g: sorted(v)[len(v) // 2] for g, v in groups.items() if len(v) >= 5}
        if len(meds) >= 2:
            hi = max(meds, key=meds.get)
            lo_g = min(meds, key=meds.get)
            st.points.append(f"Медиана по «{cats[0].name}»: {fmt_num(meds[lo_g])}–{fmt_num(meds[hi])}{unit_txt(unit)}")
            st.alt_titles.append(f"{bare(m)} по группам «{cats[0].name}»: медиана от {fmt_num(meds[lo_g])}{unit_txt(unit)} "
                                 f"({lo_g}) до {fmt_num(meds[hi])}{unit_txt(unit)} ({hi})")
            if chart == "bar":                       # вариант «сравнить группы»: медианы по убыванию
                order = sorted(meds, key=meds.get)   # у полос первая категория — внизу
                st.chart = ChartSpec(chart_type="bar", categories=order,
                                     series=[ChartSeries(name=f"Медиана, {unit}" if unit else "Медиана",
                                                         values=[meds[g] for g in order])],
                                     y_title=unit or bare(m), legend=False, data_labels=True)
    mean = sum(xs) / n
    if med and mean > med * 1.15:
        st.points.append(f"Среднее — {fmt_num(mean)}{unit_txt(unit)}: выше медианы из-за длинного хвоста")
    col = next((c for c in p.columns if c.name == m), None)
    if col and col.outliers:
        st.points.append(f"Выбросов — {col.outliers} из {n}, самый большой — {fmt_num(xs[-1])}{unit_txt(unit)}")
    st.alt_titles.insert(0, f"{bare(m)}: у половины — от {fmt_num(q1)} до {fmt_num(q3)}{unit_txt(unit)}, "
                            f"медиана {fmt_num(med)}{unit_txt(unit)}")


def _nice(x: float) -> float:
    if x <= 0:
        return 1.0
    e = 10 ** math.floor(math.log10(x))
    return next(k * e for k in (1, 2, 2.5, 5, 10) if k * e >= x)


def _relationship(t: DataTable, st: DataStory, chart: str) -> None:
    from .recommend import corr
    a, b = (st.rec.measures + [None, None])[:2]
    if not a or not b:
        raise ValueError("нет пары числовых величин")
    xa, xb = column(t, a), column(t, b)
    pts = [(x, y) for x, y in zip(xa, xb) if x is not None and y is not None]
    r, n = corr(t, a, b)
    st.chart = ChartSpec(chart_type="scatter", categories=[], series=[ChartSeries(name=b, values=[y for _, y in pts])],
                         x_values=[x for x, _ in pts], x_title=a, y_title=b, legend=False, data_labels=False)
    if r is None:
        raise ValueError("связь не посчитать")
    strength = "сильная" if abs(r) >= 0.7 else "заметная" if abs(r) >= 0.4 else "слабая" if abs(r) >= 0.2 else None
    na, nb = bare(a).lower(), bare(b).lower()
    rs = f"r = {'−' if r < 0 else '+'}{fmt_num(abs(r), 2)}"
    if strength:
        st.title = f"Чем больше {na}, тем {'ниже' if r < 0 else 'выше'} {nb}: {strength} связь, {rs}"
    else:
        st.title = f"{bare(a)} и {nb} почти не связаны: {rs}"
    dropped = len(t.rows) - n
    st.points = [f"Связь {strength}: {rs}" if strength else f"Связи нет: {rs}",       # r — и в тезисах: длинный
                 f"В расчёте {n} из {len(t.rows)} строк" + (f" ({dropped} с пропусками)" if dropped else "")]  # заголовок режут
    st.message = st.title
    # разрез по медиане x: «при сроке до 57 дней — 8,1, дольше — 6,4» — понятнее, чем r
    p = t.profile
    ua, ub = _unit_word(p, a), _unit_word(p, b)
    xs_sorted = sorted(x for x, _ in pts)
    mid = xs_sorted[len(xs_sorted) // 2]
    low = [y for x, y in pts if x <= mid]
    high = [y for x, y in pts if x > mid]
    if low and high:
        ml, mh = sum(low) / len(low), sum(high) / len(high)
        st.points.insert(1, f"{bare(a)} до {fmt_num(mid)}{ua} — в среднем {fmt_num(ml)}{ub}, больше — {fmt_num(mh)}{ub}")
        st.alt_titles.append(f"{bare(b)} в среднем {fmt_num(ml)}{ub}, если {low1(bare(a))} до {fmt_num(mid)}{ua}, "
                             f"и {fmt_num(mh)}{ub} — если больше")
    if strength and abs(r) >= 0.2:
        st.alt_titles.append(f"{bare(b)} {'падает' if r < 0 else 'растёт'}, когда растёт {low1(bare(a))} ({rs}, "
                             f"{n} {plural(n, 'объект', 'объекта', 'объектов')})")
    if chart == "column":                         # вариант «средние по корзинам»: проще читается, скрывает разброс
        lo, hi = xs_sorted[0], xs_sorted[-1]
        k = 5
        w = (hi - lo) / k or 1
        bins = [[] for _ in range(k)]
        for x, y in pts:
            bins[min(k - 1, int((x - lo) / w))].append(y)
        cats, vals = [], []
        for i, ys in enumerate(bins):
            if ys:
                cats.append(f"{fmt_num(lo + i * w)}–{fmt_num(lo + (i + 1) * w)}")
                vals.append(round(sum(ys) / len(ys), 2))
        st.chart = ChartSpec(chart_type="column", categories=cats,
                             series=[ChartSeries(name=f"Среднее «{bare(b)}»", values=vals)],
                             x_title=a, y_title=b, legend=False, data_labels=True)


def _reference(t: DataTable, st: DataStory, chart: str) -> None:
    p = t.profile
    parent = p.hierarchy[0][0] if p.hierarchy else (st.rec.dimension or None)
    m = (st.rec.measures or p.measures or [None])[0]
    if parent and m:
        groups: dict[str, list[float]] = {}
        for g, v in zip(texts(t, parent), column(t, m)):
            if v is not None:
                groups.setdefault(g, []).append(v)
        rows = sorted(groups.items(), key=lambda kv: min(kv[1]))
        unit = _unit_of(p, m)
        st.table = TableSpec(columns=[parent, "Позиций", f"от{unit_txt(unit)}", f"до{unit_txt(unit)}"],
                             rows=[[g, str(len(v)), fmt_num(min(v)), fmt_num(max(v))] for g, v in rows])
        allv = [x for v in groups.values() for x in v]
        st.title = (f"{len(t.rows)} {plural(len(t.rows), 'позиция', 'позиции', 'позиций')} в {len(groups)} "
                    f"{plural(len(groups), 'группе', 'группах', 'группах')}: {bare(m).lower()} от {fmt_num(min(allv))} "
                    f"до {fmt_num(max(allv))}{unit_txt(unit)}")
        st.points = [f"Дешевле всего — {low1(rows[0][0])}: от {fmt_num(min(rows[0][1]))}{unit_txt(unit)}",
                     f"Дороже всего — {low1(rows[-1][0])}: до {fmt_num(max(rows[-1][1]))}{unit_txt(unit)}"]
        srt = sorted(allv)
        med = srt[len(srt) // 2]
        st.points.append(f"Медиана — {fmt_num(med)}{unit_txt(unit)}: половина позиций дешевле")
        big = max(groups.items(), key=lambda kv: len(kv[1]))
        if len({len(v) for v in groups.values()}) > 1:
            st.points.append(f"Больше всего позиций — {low1(big[0])}: {len(big[1])}")
        st.alt_titles = [f"Медианная {bare(m).lower()} — {fmt_num(med)}{unit_txt(unit)}; дороже всего "
                         f"{low1(rows[-1][0])} — до {fmt_num(max(rows[-1][1]))}{unit_txt(unit)}",
                         f"Самая доступная группа — {low1(rows[0][0])}: от {fmt_num(min(rows[0][1]))}{unit_txt(unit)}"]
        if chart == "bar":                           # вариант «состав линейки»: число позиций по группам
            cnt = sorted(groups.items(), key=lambda kv: len(kv[1]))
            st.table = None
            st.chart = ChartSpec(chart_type="bar", categories=[g for g, _ in cnt],
                                 series=[ChartSeries(name="Позиций", values=[float(len(v)) for _, v in cnt])],
                                 y_title="позиций", legend=False, data_labels=True)
    else:
        st.table = TableSpec(columns=t.columns[:5], rows=[[str(c) for c in r[:5]] for r in t.rows[:7]])
        st.title = f"{t.title}: первые 7 из {len(t.rows)} строк"
    st.message = st.title


def _kpi(t: DataTable, st: DataStory, chart: str) -> None:
    """Несколько итоговых цифр (часто с разными единицами): крупная цифра + подпись на карточку. Значение — как в
    данных («99,95», а не округлённое «100»), единица — из колонки «Единица» строки или из имени показателя."""
    from .recommend import row_units, unit_column
    p = t.profile
    m = p.measures[0]
    name_col = next((c for c in t.columns if c not in (m, unit_column(t))), t.columns[0])
    names = texts(t, name_col)
    raw = texts(t, m)
    vals = column(t, m)
    units = row_units(t)
    for n, r, v, u in zip(names, raw, vals, units):
        if v is None or not n:
            continue
        u = (u if u is not None else (_unit_of(p, m) or "")).strip()
        st.kpis.append((n, r if re.fullmatch(r"-?[\d  ]+(?:[.,]\d+)?", r) else fmt_num(v), u))
    st.points = [f"{n}: {v}{_glue(u)}" for n, v, u in st.kpis]
    named = t.title and t.title != t.id and t.title not in t.columns   # «Значение» — имя колонки, а не название
    head = bare(t.title) if named else "Ключевые показатели"
    st.title = f"{head}: " + ", ".join(f"{low1(n)} — {v}{_glue(u)}" for n, v, u in st.kpis[:2])
    n0, v0, u0 = st.kpis[0]
    # короче — тоже вывод про весь слайд: заголовок не сжимается до одной карточки («NPS клиентов — 47»)
    k = len(st.kpis)
    st.alt_titles = [f"{head}: {low1(n0)} — {v0}{_glue(u0)}",
                     f"{k} {plural(k, 'ключевой показатель', 'ключевых показателя', 'ключевых показателей')}"]
    if chart == "column":
        ok = [(n, v) for n, v in zip(names, vals) if v is not None]
        st.chart = ChartSpec(chart_type="column", categories=[n for n, _ in ok], series=[ChartSeries(name=m, values=[v for _, v in ok])],
                             y_title=_unit_of(p, m) or m, legend=False, data_labels=True)
    st.message = "; ".join(st.points)


def _glue(u: str) -> str:
    """«99,95%», «3 дня», «47» — единица к цифре."""
    return "" if not u else u if u in ("%", "‰", "₽", "$", "€") else f" {u}"


def _none(t: DataTable, st: DataStory, chart: str, reason: str | None = None) -> None:
    why = reason or "; ".join(st.rec.task_reasons) or "колонки не распознаны как числа, даты или категории"
    st.rec.task = "none"
    st.chart = st.table = None
    st.title = f"Данные «{t.title}» не подходят для графика"
    st.message = f"Вместо нечитаемого графика — пояснение: {why}."
    st.points = [st.message, f"Файл: {t.source or t.id}, {len(t.rows)} строк × {len(t.columns)} колонок"]


_BUILDERS.update({"trend": _trend, "composition": _composition, "comparison": _comparison, "distribution": _distribution,
                  "relationship": _relationship, "reference": _reference, "kpi": _kpi, "none": _none})
