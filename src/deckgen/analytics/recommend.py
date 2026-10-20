"""Аналитическая задача и рейтинг визуализаций — по профилю данных и цели пользователя из текста.

Задачи: динамика (trend), сравнение категорий (comparison), структура долей (composition), распределение
(distribution), взаимосвязь (relationship), справочные значения (reference), ключевые показатели (kpi).
Ни одно правило не смотрит на формат файла: только на профиль (время, категории, показатели, доли, размер)
и на слова пользователя («покажите рост», «сравните регионы»). Каждый вариант графика несёт причины —
для заметок спикера, UI и скринкаста («почему выбран именно этот тип»).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..models import ColumnProfile, DataTable, TableProfile, VizOption
from .profile import _plural as plural
from .profile import to_number


def fmt_num(x: float | None, nd: int = 1) -> str:
    """Число по-русски: «1 250», «6,3», «2,57»."""
    if x is None:
        return "—"
    if nd == 0 or abs(x) >= 100 or float(x).is_integer():
        return f"{x:,.0f}".replace(",", " ")
    return f"{x:.{nd}f}".rstrip("0").rstrip(".").replace(".", ",")

TASKS = ("trend", "comparison", "composition", "distribution", "relationship", "reference", "kpi")
TASK_RU = {"trend": "динамика", "comparison": "сравнение категорий", "composition": "структура долей",
           "distribution": "распределение", "relationship": "взаимосвязь величин", "reference": "справочные значения",
           "kpi": "ключевые показатели", "none": "данные не интерпретируются"}
CHART_RU = {"line": "линейный график", "area": "диаграмма с областями", "column": "столбчатая диаграмма",
            "bar": "горизонтальные полосы", "column_stacked": "накопительные столбцы",
            "column_clustered": "сгруппированные столбцы", "bar_stacked": "накопительные полосы",
            "histogram": "гистограмма распределения", "pie": "круговая диаграмма", "doughnut": "кольцевая диаграмма",
            "scatter": "диаграмма рассеяния", "table": "таблица", "kpi": "карточки ключевых показателей",
            "table_full": "полная таблица"}

# намерение пользователя -> задача (слова цели сильнее эвристик профиля)
_INTENT = [
    ("trend", r"\bрост|динамик|тренд|измени|по месяц|по годам|по кварталам|за (два|три|\d+) (года|лет|месяц)|"
              r"вырос|снизил|увеличил|упал"),
    ("comparison", r"сравн|лидер|рейтинг|где мы сильн|кто больше|по регион|сопостав|топ[- ]?\d*"),
    ("composition", r"доля|долю|доли|структур|из чего состоит|состав|разбивк|какая часть"),
    ("distribution", r"распредел|разброс|сколько .{0,40}(дольше|больше|меньше|выше|ниже)|медиан|типичн|хвост"),
    ("relationship", r"связ[ьаи]|связан|зависит|зависимост|влия|коррел|чем больше|чем дольше"),
    ("reference", r"справочн|прайс|каталог|перечень|список услуг|не нужно выводить .{0,20}целиком"),
    ("kpi", r"ключев\w* (показател|цифр|метрик)|крупн\w* цифр|\bkpi\b|итогов\w* цифр"),
]


@dataclass
class Recommendation:
    task: str
    task_reasons: list[str]
    options: list[VizOption]
    goal: str | None = None
    measures: list[str] = field(default_factory=list)     # какие показатели показывать (по цели и масштабу)
    dimension: str | None = None                           # ось категорий / времени
    notes: list[str] = field(default_factory=list)         # компромиссы («вторая метрика другого масштаба — не на графике»)

    @property
    def chart(self) -> str:
        return self.options[0].chart if self.options else "table"


# ----------------------------------------------------------------------------- цель из текста

def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[а-яёa-z]{4,}", text.lower())}


def goal_for(t: DataTable, text: str) -> str | None:
    """Абзац/предложение брифа про этот датасет: по имени файла, названию таблицы и колонкам."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]
    sents = [s for p in paras for s in re.split(r"(?<=[.!?])\s+", p) if s.strip()]
    fname = (t.source or "").split(",")[0].split(":")[0].strip().lower()
    names = {t.id.lower(), fname, fname.rsplit(".", 1)[0]} - {""}
    keys = _stems(t.title + " " + " ".join(t.columns))
    best, best_score = None, 0.0
    for p in paras + sents:
        low = p.lower()
        score = 10.0 if any(n and n in low for n in names) else 0.0
        score += len(keys & _stems(p)) * 1.0
        score -= len(p) / 2000                               # при равенстве — короче (точнее)
        if score > best_score:
            best, best_score = p, score
    if best_score < 2:
        return None
    home = next((p for p in paras if best in p), best)          # короткий абзац про датасет — целиком:
    return home if len(home) <= 400 else best                   # «…и выручка. Важно, во сколько раз выросла выручка»


def intents(goal: str | None) -> set[str]:
    low = (goal or "").lower().replace("ё", "е")
    return {task for task, rx in _INTENT if re.search(rx, low)}


# ----------------------------------------------------------------------------- задача

_UNIT_COL = re.compile(r"^(ед\.?(\s*изм\.?)?|единиц\w*( измерения)?|unit\w*)$", re.I)


def unit_column(t: DataTable) -> str | None:
    """Колонка «Единица»: у каждой строки своя единица (%, дни, шт.)."""
    return next((c for c in t.columns if _UNIT_COL.match(c.strip())), None)


def row_units(t: DataTable) -> list[str | None]:
    """Единица каждой строки: из колонки «Единица» («» — без единицы), иначе None."""
    col = unit_column(t)
    if col is None:
        return [None] * len(t.rows)
    k = t.columns.index(col)
    return [str(r[k]).strip() if k < len(r) else "" for r in t.rows]


def _col(p: TableProfile, name: str | None) -> ColumnProfile | None:
    return next((c for c in p.columns if c.name == name), None)


def task_scores(t: DataTable, goal: str | None) -> list[tuple[str, float, list[str]]]:
    p = t.profile
    want = intents(goal)
    cats = [c for c in p.columns if c.kind == "category"]
    main_cat = cats[0] if cats else None
    one_row_per_cat = bool(main_cat) and main_cat.unique == p.rows - main_cat.missing
    s: dict[str, float] = {k: 0.0 for k in TASKS}
    why: dict[str, list[str]] = {k: [] for k in TASKS}

    if p.time_axis and p.measures:
        tc = _col(p, p.time_axis)
        events = p.rows > 60 and tc and tc.granularity == "day"
        s["trend"] += 2 if events else 5
        why["trend"].append(f"есть ось времени «{p.time_axis}» и показатели" + (" (но это отдельные события)" if events else ""))
    if p.periods_in_header:
        s["trend"] += 3
        s["composition"] += 3
        why["trend"].append(f"периоды в заголовках: {', '.join(p.periods_in_header)}")
        why["composition"].append(f"строки складываются в итог по каждому периоду ({', '.join(p.periods_in_header)})")
    if main_cat and p.measures and 2 <= main_cat.unique <= 30 and one_row_per_cat:
        s["comparison"] += 4
        why["comparison"].append(f"по одной строке на категорию «{main_cat.name}» ({main_cat.unique}) и есть показатели")
    if p.shares:
        s["composition"] += 6
        why["composition"].append(f"«{p.shares[0]}» — доли, сумма ≈ 100%")
    big = [c for c in p.columns if c.kind == "number" and c.name in p.measures]
    if big and p.rows >= 30 and not p.periods_in_header:
        m = big[0] if len(big) == 1 else max(big, key=lambda c: (c.outliers, c.unique))
        s["distribution"] += 3 + (1 if p.rows >= 100 else 0) + (1 if (m.skew or 0) > 1 or m.outliers else 0)
        why["distribution"].append(f"{p.rows} значений «{m.name}»" + (", длинный хвост и выбросы" if m.outliers else ""))
    if len(p.measures) >= 2 and p.rows >= 20:
        s["relationship"] += 3
        why["relationship"].append(f"две и больше числовые величины на {p.rows} объектах")
    if p.size == "reference" or (p.hierarchy and p.rows > 50):
        s["reference"] += 3 + (2 if p.rows > 200 else 0)
        why["reference"].append(f"{p.rows} строк" + (f", иерархия «{p.hierarchy[0][0]}» → «{p.hierarchy[0][1]}»"
                                                     if p.hierarchy else ""))
    if p.rows <= 6 and p.measures:
        s["kpi"] += 3 if p.rows <= 4 else 1
        why["kpi"].append(f"всего {p.rows} значения — это ключевые цифры, а не ряд")
        units = row_units(t)
        if len({u for u in units if u is not None}) >= 2:      # 99,95% и 118 партнёров на одной оси не сравнить
            s["kpi"] += 4
            s["comparison"] -= 2
            why["kpi"].append("у строк разные единицы — сравнивать столбцами нельзя, только крупными цифрами")
    feasible = {"trend": bool(p.time_axis or p.periods_in_header), "relationship": len(p.measures) >= 2,
                "distribution": bool(p.measures) and p.rows >= 10, "composition": bool(p.measures),
                "comparison": bool(p.measures), "kpi": bool(p.measures) and p.rows <= 8, "reference": True}
    for task in want:
        if not feasible.get(task, True):     # «скорость роста» в тексте не делает динамикой таблицу без времени
            continue
        s[task] += 5
        why[task].insert(0, f"цель в тексте: «{_short(goal)}»")
    if not p.typable:
        return [("none", 1.0, ["нет ни числовых показателей, ни категорий"])]
    ranked = sorted(((k, v, why[k]) for k, v in s.items() if v > 0), key=lambda x: -x[1])
    return ranked or [("reference", 0.5, ["тип задачи не определён — показываем данные как справку"])]


def _short(text: str | None, n: int = 70) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0] + "…"


# ----------------------------------------------------------------------------- выбор показателей

def pick_measures(t: DataTable, goal: str | None, k: int = 2) -> list[str]:
    """Показатели под цель: совпадение слов цели с названием колонки, иначе — по порядку. Несопоставимый
    масштаб (люди и миллионы) на одной оси не показываем."""
    p = t.profile
    ms = [m for m in p.measures if m not in p.periods_in_header]
    if not ms:
        return []
    words = [w[:5] for w in re.findall(r"[а-яёa-z]{4,}", (goal or "").lower())]

    def hits(m: str) -> int:                         # «выручка» дважды в цели важнее «активных компаний» по разу
        return max((words.count(st) for st in _stems(m)), default=0)
    ranked = sorted(ms, key=lambda m: (-hits(m), ms.index(m)))
    out = [ranked[0]]
    base = _col(p, ranked[0])
    for m in ranked[1:]:
        c = _col(p, m)
        if len(out) >= k or not c or not base or base.max is None or c.max is None:
            continue
        hi, lo = max(abs(base.max), abs(c.max)) or 1, min(abs(base.max), abs(c.max)) or 1e-9
        if hi / lo <= 8 and (c.unit or "") == (base.unit or ""):
            out.append(m)
    return out


def corr(t: DataTable, a: str, b: str) -> tuple[float | None, int]:
    ia, ib = t.columns.index(a), t.columns.index(b)
    pairs = [(to_number(r[ia]), to_number(r[ib])) for r in t.rows]
    pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
    n = len(pairs)
    if n < 5:
        return None, n
    mx, my = sum(x for x, _ in pairs) / n, sum(y for _, y in pairs) / n
    sx = sum((x - mx) ** 2 for x, _ in pairs) ** 0.5
    sy = sum((y - my) ** 2 for _, y in pairs) ** 0.5
    if not sx or not sy:
        return None, n
    return sum((x - mx) * (y - my) for x, y in pairs) / (sx * sy), n


def pick_xy(t: DataTable, goal: str | None) -> tuple[str, str] | None:
    """Пара для рассеяния: из цели («скорость внедрения» × «оценка»), иначе — с самой сильной связью."""
    ms = [m for m in t.profile.measures]
    if len(ms) < 2:
        return None
    g = _stems(goal or "")
    hit = [m for m in ms if g & _stems(m)]
    if len(hit) >= 2:
        return hit[0], hit[1]
    best = max(((a, b) for i, a in enumerate(ms) for b in ms[i + 1:]), key=lambda ab: abs(corr(t, *ab)[0] or 0))
    return best


# ----------------------------------------------------------------------------- рейтинг графиков

def recommend(t: DataTable, text: str = "", goal: str | None = None) -> Recommendation:
    goal = goal if goal is not None else goal_for(t, text)
    tasks = task_scores(t, goal)
    task, _, reasons = tasks[0]
    p = t.profile
    if task == "none":
        return Recommendation("none", reasons, [VizOption(chart="table", score=1, reasons=[
            "колонки не распознаны как числа, даты или категории — вместо нечитаемого графика сообщение"])], goal)
    rec = Recommendation(task, reasons, [], goal)
    rec.measures = pick_measures(t, goal)
    cats = [c for c in p.columns if c.kind == "category"]
    rec.dimension = p.time_axis if task == "trend" and p.time_axis else (cats[0].name if cats else None)
    opts: list[VizOption] = []

    def add(chart: str, score: float, *why: str) -> None:
        opts.append(VizOption(chart=chart, score=round(score, 1), reasons=[w for w in why if w]))

    if task == "trend" and p.periods_in_header and not p.time_axis:
        n = len(p.periods_in_header)
        add("column_stacked", 9, f"{n} периода по горизонтали, {p.rows} статей складываются в итог периода",
            "видно и рост итога, и вклад каждой статьи")
        add("line", 7, "линия на статью показывает динамику, но теряется итог")
        add("table", 3, "таблица точна, но вывод из неё не виден с первого взгляда")
    elif task == "trend":
        tc = _col(p, p.time_axis)
        n = p.rows
        forms = {"day": ("день", "дня", "дней"), "month": ("месяц", "месяца", "месяцев"),
                 "quarter": ("квартал", "квартала", "кварталов"), "year": ("год", "года", "лет")}
        gran = plural(n, *forms.get(tc.granularity or "", ("точка", "точки", "точек")))
        add("line", 9, f"{n} {gran} по оси времени — линия показывает направление и сезонность")
        add("column", 7 if n <= 12 else 5, f"столбцы читаются при ≤ 12 точках; здесь {n}"
            + (" — частокол" if n > 12 else ""))
        if len(rec.measures) == 1 and len(p.measures) > 1:
            other = [m for m in p.measures if m not in rec.measures][0]
            rec.notes.append(f"«{other}» другого масштаба — на одной оси с «{rec.measures[0]}» не показываем")
        add("table", 3, "таблица на столько точек не читается")
    elif task == "composition" and p.periods_in_header:
        add("column_stacked", 9, f"структура по периодам ({', '.join(p.periods_in_header)}): слои — {p.rows} статей",
            "одновременно видны итог периода и вклад каждой статьи")
        add("column", 6, "сгруппированные столбцы точнее сравнивают статьи, но не показывают итог")
        add("table", 3, "таблица — если важны точные значения, а не картина")
    elif task == "composition":
        parts = cats[0].unique if cats else p.rows
        add("doughnut", 9 if parts <= 6 else 6, f"{parts} частей одного целого (сумма ≈ 100%)"
            + ("" if parts <= 6 else " — больше 6 частей, мелкие объединяются в «Прочее»"))
        add("bar", 8 if parts > 4 else 7, "отсортированные полосы точнее сравнивают доли между собой")
        add("pie", 6 if parts <= 3 else 4, "круговая — только для 2–3 частей; здесь их " + str(parts))
    elif task == "comparison":
        n = cats[0].unique if cats else p.rows
        longnames = cats and max((len(v) for v, _ in cats[0].top), default=0) > 14
        if n > 6 or longnames:
            add("bar", 9, f"{n} категорий, отсортированных по значению: подписи читаются горизонтально")
            add("column", 7, "столбцы — если категорий немного и подписи короткие")
        else:
            add("column", 9, f"{n} категорий, отсортированных по значению")
            add("bar", 8, "полосы — если подписи длинные")
        if len(p.measures) > 1:
            add("table", 5, f"{len(p.measures)} показателя на категорию — таблица сохранит все, график покажет главный")
        else:
            add("table", 3, "таблица — для точных значений")
    elif task == "distribution":
        m = rec.measures[0] if rec.measures else p.measures[0]
        c = _col(p, m)
        add("histogram", 9, f"{p.rows} значений «{m}»: гистограмма показывает форму распределения, медиану и хвост"
            + (f" (выбросы до {fmt_num(c.max)})" if c and c.outliers else ""))
        if cats:
            add("bar", 6, f"медианы по «{cats[0].name}» — если важнее сравнить группы, чем форму")
        add("table", 2, f"таблица из {p.rows} строк не читается; линия по номерам строк смысла не имеет — нет оси времени")
    elif task == "relationship":
        xy = pick_xy(t, goal)
        r, n = corr(t, *xy) if xy else (None, 0)
        if xy:
            rec.measures = list(xy)
        add("scatter", 9, f"две числовые величины, {n} {plural(n, 'объект', 'объекта', 'объектов')} с обоими "
            f"значениями — каждая точка один объект"
            + (f"; r = {r:+.2f}".replace(".", ",") if r is not None else ""))
        add("column", 5, "средние по корзинам первой величины — проще читается, но скрывает разброс")
        add("table", 2, "таблица не показывает связь")
    elif task == "reference":
        groups = p.hierarchy[0][0] if p.hierarchy else (cats[0].name if cats else None)
        add("table", 9, f"{p.rows} строк на слайд не помещаются: сводка по «{groups}» — число позиций и диапазон"
            if groups else f"{p.rows} строк: показываем первые и предупреждаем о разбиении")
        if groups:
            add("bar", 6, f"число позиций по «{groups}» — если важен состав линейки, а не цены")
        k = max(1, -(-p.rows // 7))
        add("table", 3, f"полная таблица — разбить на {k} {plural(k, 'слайд', 'слайда', 'слайдов')} по 7 строк, "
            "читать неудобно")
        opts[-1].chart = "table_full"
    elif task == "kpi":
        add("kpi", 9, f"{p.rows} ключевых значения — крупные цифры с подписями")
        add("column", 5, "столбцы для 2–3 значений избыточны")
    opts.sort(key=lambda o: -o.score)
    rec.options = opts[:3]
    if len(tasks) > 1:
        alt = ", ".join(TASK_RU.get(k, k) for k, _, _ in tasks[1:3])
        rec.task_reasons = reasons + [f"другие возможные задачи: {alt}"]
    return rec
