"""Загрузка табличных данных любого вида в DataTable: CSV (любой разделитель, десятичная запятая, cp1251),
XLSX (все листы, текстовые листы — в прозу), табличный JSON (записи, колонки, split, вложенный список),
таблицы внутри TXT/MD (markdown с «|», TSV, колонки, выровненные пробелами).

Значения остаются строками как в источнике — типы определяет профиль (`profile.py`) одинаково для всех
форматов: «формат файла → тип графика» не зашито нигде.
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..models import DataTable

DATA_SUFFIXES = (".csv", ".tsv", ".xlsx", ".xlsm", ".xls", ".json", ".txt", ".md")
_DELIMS = [";", ",", "\t", "|"]
_MIN_ROWS = 2                                   # заголовок + хотя бы 1 строка данных


@dataclass
class Ingested:
    tables: list[DataTable] = field(default_factory=list)
    prose: str = ""                             # текст вне таблиц (TXT/MD, текстовые листы XLSX)
    notes: list[str] = field(default_factory=list)


def read_any(path: str | Path) -> Ingested:
    p = Path(path)
    suf = p.suffix.lower()
    try:
        if suf in (".csv", ".tsv"):
            return _from_csv(p)
        if suf in (".xlsx", ".xlsm", ".xls"):
            return _from_excel(p)
        if suf == ".json":
            return _from_json(p)
        if suf in (".txt", ".md"):
            return from_text(read_text(p), p.stem)
    except Exception as e:  # noqa: BLE001 — битый файл не должен ронять сборку колоды
        return Ingested(notes=[f"{p.name}: не прочитан ({type(e).__name__}: {e})"])
    return Ingested()


def read_text(p: Path) -> str:
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


# ----------------------------------------------------------------------------- CSV

def sniff_delimiter(text: str) -> str:
    """Разделитель — тот, при котором строки делятся на одинаковое число колонок; при равенстве — где колонок
    больше. «;» с десятичной запятой («6,3») по запятой тоже делится ровно на 2 — поэтому важно второе правило."""
    lines = [ln for ln in text.splitlines() if ln.strip()][:60]
    best, best_key = ",", (-1.0, 0)
    for d in _DELIMS:
        counts = [len(r) for r in csv.reader(lines, delimiter=d)]
        if not counts:
            continue
        mode = max(set(counts), key=counts.count)
        if mode < 2:
            continue
        key = (round(counts.count(mode) / len(counts), 1), mode)
        if key > best_key:
            best, best_key = d, key
    return best


def _from_csv(p: Path) -> Ingested:
    text = read_text(p)
    d = "\t" if p.suffix.lower() == ".tsv" else sniff_delimiter(text)
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=d) if any(c.strip() for c in r)]
    out = Ingested()
    t = make_table(p.stem, rows, source=p.name)
    if t:
        out.tables.append(t)
        if d != ",":
            out.notes.append(f"{p.name}: разделитель «{'TAB' if d == chr(9) else d}»")
    return out


# ----------------------------------------------------------------------------- Excel

def _from_excel(p: Path) -> Ingested:
    import pandas as pd
    out = Ingested()
    sheets = pd.read_excel(p, sheet_name=None, header=None, dtype=object)
    for name, df in sheets.items():
        df = df.dropna(how="all").dropna(axis=1, how="all")
        rows = [[_cell(v) for v in r] for r in df.itertuples(index=False)]
        rows = _drop_title_rows(rows)
        tid = p.stem if len(sheets) == 1 else f"{p.stem}_{name}"
        t = make_table(tid, rows, source=f"{p.name}, лист «{name}»")
        if t is None:
            text = "\n".join(" ".join(c for c in r if c) for r in rows).strip()
            if text:
                out.prose += text + "\n"
                out.notes.append(f"{p.name}: лист «{name}» — текст, а не таблица (учтён как пояснение)")
            continue
        out.tables.append(t)
    return out


def _cell(v) -> str:
    import datetime as dt
    if v is None:
        return ""
    if isinstance(v, float):
        if v != v:                              # NaN
            return ""
        return str(int(v)) if v.is_integer() else repr(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return v.strftime("%Y-%m-%d") if not isinstance(v, dt.datetime) or not (v.hour or v.minute) \
            else v.strftime("%Y-%m-%d %H:%M")
    return str(v).strip()


def _drop_title_rows(rows: list[list[str]]) -> list[list[str]]:
    """Строки-заголовки листа над таблицей («Отчёт за 2026 год») — одна непустая ячейка при широкой таблице."""
    width = max((sum(1 for c in r if c) for r in rows), default=0)
    k = 0
    while k < len(rows) - 1 and width >= 2 and sum(1 for c in rows[k] if c) < 2:
        k += 1
    return rows[k:]


# ----------------------------------------------------------------------------- JSON

def _from_json(p: Path) -> Ingested:
    data = json.loads(read_text(p))
    out = Ingested()
    for k, rows in enumerate(_json_tables(data)):
        t = make_table(p.stem if k == 0 else f"{p.stem}_{k + 1}", rows, source=p.name)
        if t:
            out.tables.append(t)
    if not out.tables:
        out.notes.append(f"{p.name}: в JSON не найдено таблицы")
    return out


def _json_tables(data) -> list[list[list[str]]]:
    import pandas as pd
    if isinstance(data, list) and data and all(isinstance(x, dict) for x in data):        # [{...}, {...}]
        df = pd.json_normalize(data)
        return [[list(map(str, df.columns))] + [[_cell(v) for v in r] for r in df.itertuples(index=False)]]
    if isinstance(data, list) and data and all(isinstance(x, list) for x in data):        # [[заголовки], [...]]
        return [[[_cell(v) for v in r] for r in data]]
    if isinstance(data, dict):
        if "columns" in data and "data" in data:                                           # orient="split"
            return [[[str(c) for c in data["columns"]]] + [[_cell(v) for v in r] for r in data["data"]]]
        lists = {k: v for k, v in data.items() if isinstance(v, list) and v and not isinstance(v[0], (dict, list))}
        if len(lists) >= 2 and len({len(v) for v in lists.values()}) == 1:                 # {"колонка": [...]}
            cols = list(lists)
            return [[cols] + [[_cell(lists[c][i]) for c in cols] for i in range(len(lists[cols[0]]))]]
        out = []
        for v in data.values():                                                            # {"data": [...]}
            if isinstance(v, (list, dict)):
                out += _json_tables(v)
        return out
    return []


# ----------------------------------------------------------------------------- таблицы внутри текста

def from_text(text: str, stem: str) -> Ingested:
    """Ищет в тексте таблицы: markdown («| a | b |»), TSV, колонки через 2+ пробела. Строка перед таблицей,
    кончающаяся двоеточием («Расходы по кварталам, млн ₽:»), — её название и единица."""
    lines = text.splitlines()
    out = Ingested()
    used: set[int] = set()
    blocks = _blocks(lines, _pipe_cells) + _blocks(lines, _tab_cells) + _blocks(lines, _space_cells, min_lines=3)
    blocks.sort()
    for start, end, rows in blocks:
        if any(i in used for i in range(start, end)):
            continue
        title, unit = _caption(lines, start)
        t = make_table(f"{stem}_{len(out.tables) + 1}" if out.tables else stem, rows, source=f"{stem}: таблица в тексте",
                       title=title, unit=unit)
        if t:
            used.update(range(start, end))
            out.tables.append(t)
    out.prose = "\n".join(ln for i, ln in enumerate(lines) if i not in used).strip()
    if out.tables:
        out.notes.append(f"{stem}: найдено таблиц в тексте — {len(out.tables)}")
    return out


def _pipe_cells(line: str) -> list[str] | None:
    s = line.strip()
    if s.count("|") < 2:
        return None
    cells = [c.strip() for c in s.strip("|").split("|")]
    if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):     # разделитель «|---|---|»
        return []
    return cells if len(cells) >= 2 else None


def _tab_cells(line: str) -> list[str] | None:
    if "\t" not in line:
        return None
    cells = [c.strip() for c in line.strip().split("\t")]
    return cells if len(cells) >= 2 else None


def _space_cells(line: str) -> list[str] | None:
    s = line.strip()
    if not s or len(s) > 160:
        return None
    cells = [c for c in re.split(r"[ ]{2,}", s) if c]
    return cells if len(cells) >= 2 else None


def _blocks(lines: list[str], cells_of, min_lines: int = 2):
    out, i = [], 0
    while i < len(lines):
        first = cells_of(lines[i])
        if not first:
            i += 1
            continue
        j, rows = i, []
        while j < len(lines):
            c = cells_of(lines[j])
            if c is None:
                break
            if c:                                # [] — строка-разделитель markdown, пропускаем
                rows.append(c)
            j += 1
        widths = {len(r) for r in rows}
        if len(rows) >= min_lines and len(widths) == 1:
            out.append((i, j, rows))
        i = max(j, i + 1)
    return out


def _caption(lines: list[str], start: int) -> tuple[str | None, str | None]:
    for k in range(start - 1, max(-1, start - 4), -1):
        s = lines[k].strip()
        if not s:
            continue
        if s.endswith(":") and len(s) < 120:
            title = s.rstrip(":").strip()
            m = re.search(r",\s*([^,]{1,15})$", title)
            return title, (m.group(1).strip() if m else None)
        break
    return None, None


# ----------------------------------------------------------------------------- общая сборка

def make_table(tid: str, rows: list[list[str]], *, source: str | None = None, title: str | None = None,
               unit: str | None = None) -> DataTable | None:
    """Строки (первая — заголовки) -> DataTable с профилем. Не таблица (одна колонка, нет данных) -> None."""
    from .profile import profile_table
    rows = [[str(c).strip() for c in r] for r in rows if any(str(c).strip() for c in r)]
    if len(rows) < _MIN_ROWS:
        return None
    width = max(len(r) for r in rows)
    if width < 2:
        return None
    rows = [r + [""] * (width - len(r)) for r in rows]
    header = [c or f"Колонка {k + 1}" for k, c in enumerate(rows[0])]
    keep = [k for k in range(width) if any(r[k] for r in rows)]          # пустые колонки выкидываем
    header = [header[k] for k in keep]
    body = [[r[k] for k in keep] for r in rows[1:]]
    tid = re.sub(r"[^\w]+", "_", tid).strip("_").lower() or "table"
    t = DataTable(id=tid, title=title or "", columns=header, rows=body, source=source, unit=unit)
    t.profile = profile_table(t)
    t.title = title or table_name(tid, header, t.profile.measures)
    return t


def table_name(tid: str, columns: list[str], measures: list[str] | None = None) -> str:
    """Название таблицы для слайда: имя файла («adoption_by_month», «regions_регионы») — брак; называем по
    показателям («Время решения, ч»), а без них — по колонкам."""
    stem = tid.replace("_", " ").strip()
    if re.search(r"[а-яё]", stem, re.I) and not re.search(r"[a-z]", stem, re.I):    # «выручка.csv» — уже название
        return stem
    names = [m for m in (measures or []) if m][:2] or [c for c in columns[1:] if c][:2] or columns[:1]
    if not any(re.search(r"[а-яё]", c, re.I) for c in names):
        return stem
    name = " и ".join(names)
    return name[:1].upper() + name[1:]
