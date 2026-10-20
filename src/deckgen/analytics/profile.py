"""Профиль таблицы: что за данные лежат в каждой колонке и в таблице целиком.

Типы — по значениям: число («1 250,4», «6,3», «12%», «1,234.5»), дата/период («2025-01», «Май 2026», «Q1 2025»,
«01.03.2026»), категория, текст, идентификатор. Пропуски — «», «н/д», «—», «n/a» и т. п. По профилю потом
выбирается аналитическая задача и график — не по формату файла.
"""
from __future__ import annotations

import math
import re

from ..models import ColumnProfile, DataTable, TableProfile

MISSING = {"", "-", "—", "–", "н/д", "нд", "н.д.", "n/a", "na", "nan", "null", "none", "?", "нет данных", "#н/д",
           "#n/a", "не указано"}
_SPACES = dict.fromkeys(map(ord, [" ", chr(0xA0), chr(0x202F), chr(0x2009)]), None)
_UNIT_STRIP = re.compile(r"(%|₽|\$|€|руб\.?|р\.|млн|млрд|тыс\.?)", re.I)
_MONTHS = {"янв": 1, "фев": 2, "мар": 3, "апр": 4, "май": 5, "мая": 5, "июн": 6, "июл": 7, "авг": 8, "сен": 9,
           "окт": 10, "ноя": 11, "дек": 12, "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7,
           "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4}
_ID_NAME = re.compile(r"(^|[^а-яёa-z])(id|код|номер|артикул|№|uuid|sku)([^а-яёa-z]|$)", re.I)
_YEAR_NAME = re.compile(r"год|year", re.I)


def is_missing(v) -> bool:
    return v is None or str(v).strip().lower() in MISSING


# ----------------------------------------------------------------------------- числа

def decimal_comma(values: list[str]) -> bool:
    """Запятая — десятичный знак, если хоть одно значение вида «6,3» / «1 250,45» (не три цифры после запятой)."""
    return any(re.search(r"\d,(\d{1,2}|\d{4,})(?!\d)", v) for v in values)


def to_number(v, comma_decimal: bool = True) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return None if isinstance(v, float) and math.isnan(v) else float(v)
    s = str(v).strip()
    if not s or s.lower() in MISSING:
        return None
    neg = s.startswith(("-", chr(0x2212))) or (s.startswith("(") and s.endswith(")"))
    s = _UNIT_STRIP.sub("", s.strip("()")).translate(_SPACES).lstrip("+-" + chr(0x2212)).strip()
    if not s or not s[0].isdigit() and not (s[0] in ".," and s[1:2].isdigit()):
        return None
    if comma_decimal:
        if re.fullmatch(r"\d+(\.\d{3})+(,\d+)?", s):            # «1.250,4»
            s = s.replace(".", "")
        s = s.replace(",", ".")
    else:
        s = s.replace(",", "")                                   # «1,234.5»
    if not re.fullmatch(r"\d*\.?\d+(e[-+]?\d+)?", s, re.I):
        return None
    x = float(s)
    return -x if neg else x


# ----------------------------------------------------------------------------- даты и периоды

def to_period(v) -> tuple[str, str] | None:
    """-> (ключ для сортировки «2025-03» / «2025-Q1» / «2025-03-01», гранулярность) или None."""
    s = str(v).strip().lower().replace("ё", "е")
    if not s or s in MISSING:
        return None
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ t]\d{1,2}:\d{2}(?::\d{2})?)?", s):
        return f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}", "day"
    if m := re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", s):
        if int(m[2]) <= 12 and int(m[1]) <= 31:
            return f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}", "day"
    if m := re.fullmatch(r"(\d{4})[-./](\d{1,2})", s):
        if 1 <= int(m[2]) <= 12:
            return f"{m[1]}-{int(m[2]):02d}", "month"
    if m := re.fullmatch(r"(\d{1,2})[./](\d{4})", s):
        if 1 <= int(m[1]) <= 12:
            return f"{m[2]}-{int(m[1]):02d}", "month"
    if m := re.fullmatch(r"([а-яa-z]{3,9})\.?(?:\s+|-|')(\d{2}|\d{4})(?:\s*г\.?)?", s):
        mon = _MONTHS.get(m[1][:3])
        if mon:
            y = int(m[2]) + (2000 if len(m[2]) == 2 else 0)
            return f"{y}-{mon:02d}", "month"
    if m := re.fullmatch(r"([а-яa-z]{3,9})", s):
        mon = _MONTHS.get(m[1][:3])
        if mon and (len(m[1]) <= 4 or m[1][:3] in ("янв", "фев", "мар", "апр", "июн", "июл", "авг", "сен", "окт", "ноя",
                                                     "дек") or m[1] in ("май", "мая", "may")):
            return f"0000-{mon:02d}", "month"
    q = (re.fullmatch(r"q([1-4])(?:\s*[-/']?\s*(\d{4}))?", s) or re.fullmatch(r"(\d{4})\s*[-/]?\s*q([1-4])", s)
         or re.fullmatch(r"([1-4])\s*(?:кв\.?|квартал)(?:\s*(\d{4}))?(?:\s*г\.?)?", s)
         or re.fullmatch(r"(i{1,3}|iv)\s*(?:кв\.?|квартал)(?:\s*(\d{4}))?(?:\s*г\.?)?", s))
    if q:
        a, b = q[1], q[2] if q.lastindex and q.lastindex >= 2 else None
        if a.isdigit() and len(a) == 4:                          # «2025 Q1»
            a, b = b, a
        n = _ROMAN.get(a, int(a) if a.isdigit() else 0)
        return f"{b or '0000'}-Q{n}", "quarter"
    return None


def _is_year_column(name: str, nums: list[float]) -> bool:
    return bool(nums) and all(x.is_integer() and 1990 <= x <= 2100 for x in nums) and (
        bool(_YEAR_NAME.search(name)) or len(set(nums)) == len(nums) and sorted(nums) == nums)


# ----------------------------------------------------------------------------- колонка

def unit_of(name: str) -> str | None:
    m = re.search(r"\(([^)]{1,15})\)\s*$", name) or re.search(r",\s*([^,()]{1,15})$", name)
    return m.group(1).strip() if m else None


def profile_column(name: str, raw: list, table_unit: str | None = None) -> ColumnProfile:
    vals = [str(v).strip() for v in raw]
    present = [v for v in vals if not is_missing(v)]
    miss = len(vals) - len(present)
    cp = ColumnProfile(name=name, kind="empty", missing=miss, missing_share=round(miss / len(vals), 3) if vals else 0.0,
                       unique=len(set(present)))
    if not present:
        return cp
    comma = decimal_comma(present)
    nums = [to_number(v, comma) for v in present]
    ok = [x for x in nums if x is not None]
    periods = [to_period(v) for v in present]
    per_ok = [p for p in periods if p]

    if len(per_ok) >= 0.9 * len(present) and not (len(ok) == len(present) and not _is_year_column(name, ok)):
        cp.kind = "date"
        grans = [g for _, g in per_ok]
        cp.granularity = max(set(grans), key=grans.count)
        keys = sorted(k for k, _ in per_ok)
        cp.start, cp.end = keys[0], keys[-1]
        return cp
    if ok and len(ok) >= 0.9 * len(present):
        if _is_year_column(name, ok):
            cp.kind, cp.granularity = "date", "year"
            cp.start, cp.end = str(int(min(ok))), str(int(max(ok)))
            return cp
        if _ID_NAME.search(name) and len(set(ok)) == len(ok) and all(x.is_integer() for x in ok):
            cp.kind = "id"
            return cp
        cp.kind = "number"
        _num_stats(cp, ok)
        cp.unit = unit_of(name) or ("%" if any(v.endswith("%") for v in present) else None) or table_unit
        return cp
    avg_len = sum(len(v) for v in present) / len(present)
    unique_ratio = len(set(present)) / len(present)
    id_like = sum(1 for v in present if re.fullmatch(r"[^\d]{0,12}\d{2,}", v)) >= 0.9 * len(present)
    if (unique_ratio >= 0.95 and len(present) > 12 and (id_like or _ID_NAME.search(name))) or \
            (_ID_NAME.search(name) and unique_ratio >= 0.95):
        cp.kind = "id"
    elif avg_len <= 40 and (len(set(present)) <= 30 or unique_ratio <= 0.5):
        cp.kind = "category"
        counts: dict[str, int] = {}
        for v in present:
            counts[v] = counts.get(v, 0) + 1
        cp.top = sorted(counts.items(), key=lambda kv: -kv[1])[:5]
    else:
        cp.kind = "text"
    return cp


def _num_stats(cp: ColumnProfile, xs: list[float]) -> None:
    import pandas as pd
    s = pd.Series(xs, dtype=float)
    q1, q3 = s.quantile(0.25), s.quantile(0.75)
    iqr = q3 - q1
    cp.min, cp.max, cp.mean, cp.median = (round(float(s.min()), 4), round(float(s.max()), 4),
                                          round(float(s.mean()), 4), round(float(s.median()), 4))
    cp.std = round(float(s.std()), 4) if len(s) > 1 else 0.0
    cp.total = round(float(s.sum()), 4)
    cp.integer = all(x.is_integer() for x in xs)
    cp.skew = round(float(s.skew()), 3) if len(s) > 2 and cp.std else 0.0
    if iqr > 0 and len(s) >= 20:                     # на 9 регионах лидеры — не выбросы
        cp.outliers = int(((s < q1 - 1.5 * iqr) | (s > q3 + 1.5 * iqr)).sum())
        cp.outliers_extreme = int(((s < q1 - 3 * iqr) | (s > q3 + 3 * iqr)).sum())


# ----------------------------------------------------------------------------- таблица

def profile_table(t: DataTable) -> TableProfile:
    cols = [profile_column(c, [r[k] if k < len(r) else "" for r in t.rows], t.unit) for k, c in enumerate(t.columns)]
    n = len(t.rows)
    tp = TableProfile(rows=n, cols=len(cols), columns=cols)
    tp.measures = [c.name for c in cols if c.kind == "number"]
    tp.ids = [c.name for c in cols if c.kind == "id"]
    dates = [c for c in cols if c.kind == "date"]
    cats = [c for c in cols if c.kind == "category"]
    tp.dimensions = [c.name for c in dates + cats]
    if dates:
        d = dates[0]
        tp.time_axis, tp.time_granularity = d.name, d.granularity
        k = t.columns.index(d.name)
        keys = [p[0] for p in (to_period(r[k]) for r in t.rows) if p]
        tp.time_sorted = keys == sorted(keys) or keys == sorted(keys, reverse=True)
    heads = [h for h in t.columns[1:] if to_period(h)]
    if len(heads) >= 2 and len(heads) >= 0.6 * (len(t.columns) - 1):
        tp.periods_in_header = heads
        tp.time_granularity = tp.time_granularity or to_period(heads[0])[1]
    tp.hierarchy = _hierarchy(t, cats)
    tp.shares = [c.name for c in cols if c.kind == "number" and _is_share(c, n)]
    cells = n * len(cols)
    tp.missing_share = round(sum(c.missing for c in cols) / cells, 3) if cells else 0.0
    tp.size = ("tiny" if n <= 3 else "small" if n <= 12 else "medium" if n <= 50 else "large" if n <= 200
               else "reference")
    tp.typable = bool(tp.measures or tp.periods_in_header or (cats and n > 1))
    tp.notes = _notes(tp, t)
    return tp


def _hierarchy(t: DataTable, cats) -> list[tuple[str, str]]:
    out = []
    for a in cats:
        for b in cats:
            if a is b or a.unique >= b.unique or a.unique < 3:     # 2 значения («за ТБ / за экземпляр») — атрибут
                continue
            ia, ib = t.columns.index(a.name), t.columns.index(b.name)
            parent: dict[str, set[str]] = {}
            for r in t.rows:
                if not is_missing(r[ib]) and not is_missing(r[ia]):
                    parent.setdefault(r[ib], set()).add(r[ia])
            if parent and all(len(v) == 1 for v in parent.values()):
                out.append((a.name, b.name))
    return out


def _is_share(c: ColumnProfile, n: int) -> bool:
    if c.total is None or c.min is None or c.min < 0 or n < 2:
        return False
    named = c.unit == "%" or re.search(r"доля|share|%", c.name, re.I)
    return bool(named and (95 <= c.total <= 105 or 0.95 <= c.total <= 1.05))


def _fmt(x: float | None) -> str:
    if x is None:
        return "—"
    if abs(x) >= 100 or float(x).is_integer():
        return f"{x:,.0f}".replace(",", " ")
    return f"{x:.1f}".replace(".", ",")


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many


def _notes(tp: TableProfile, t: DataTable) -> list[str]:
    notes = [f"{tp.rows} {_plural(tp.rows, 'строка', 'строки', 'строк')} × {tp.cols} "
             f"{_plural(tp.cols, 'колонка', 'колонки', 'колонок')}"]
    if tp.time_axis:
        c = next(c for c in tp.columns if c.name == tp.time_axis)
        gran = {"day": "дни", "month": "месяцы", "quarter": "кварталы", "year": "годы"}.get(c.granularity or "", "")
        notes.append(f"время по строкам: «{c.name}», {gran}, {c.start} — {c.end}")
    if tp.periods_in_header:
        notes.append(f"периоды в заголовках колонок: {', '.join(tp.periods_in_header)}")
    if tp.measures:
        notes.append("показатели: " + ", ".join(f"«{m}»" for m in tp.measures))
    cats = [c for c in tp.columns if c.kind == "category"]
    if cats:
        notes.append("категории: " + ", ".join(f"«{c.name}» ({c.unique})" for c in cats))
    for a, b in tp.hierarchy:
        notes.append(f"иерархия: «{a}» → «{b}»")
    for s in tp.shares:
        notes.append(f"«{s}» — доли, сумма ≈ 100%")
    for c in tp.columns:
        if c.missing_share >= 0.02:
            notes.append(f"пропуски в «{c.name}»: {c.missing} из {tp.rows} ({c.missing_share:.0%})")
        if c.kind == "number" and c.outliers:
            notes.append(f"выбросы в «{c.name}»: {c.outliers} (до {_fmt(c.max)}), медиана {_fmt(c.median)}")
    if tp.ids:
        notes.append("идентификаторы (не для графика): " + ", ".join(f"«{i}»" for i in tp.ids))
    if not tp.typable:
        notes.append("нет ни показателей, ни категорий — график не построить")
    return notes
