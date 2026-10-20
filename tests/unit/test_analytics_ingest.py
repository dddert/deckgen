"""Загрузка данных любого вида и профиль таблицы (второй этап: интерпретация данных)."""
from __future__ import annotations

import json

import pytest
from openpyxl import Workbook

from deckgen.analytics.ingest import from_text, make_table, read_any, sniff_delimiter
from deckgen.analytics.profile import to_number, to_period


@pytest.mark.parametrize("s,comma,want", [
    ("1 250,4", True, 1250.4), ("6,3", True, 6.3), ("12%", True, 12.0), ("−5", True, -5.0), ("(15)", True, -15.0),
    ("1.250,4", True, 1250.4), ("1,234.5", False, 1234.5), ("3 400 ₽", True, 3400.0), ("н/д", True, None),
    ("—", True, None), ("abc", True, None), ("2,3 млн", True, 2.3),
])
def test_to_number(s, comma, want):
    assert to_number(s, comma) == want


@pytest.mark.parametrize("s,want", [
    ("2025-01", ("2025-01", "month")), ("Май 2026", ("2026-05", "month")), ("янв 25", ("2025-01", "month")),
    ("01.03.2026", ("2026-03-01", "day")), ("2026-03-01", ("2026-03-01", "day")), ("Q1 2025", ("2025-Q1", "quarter")),
    ("2025 Q3", ("2025-Q3", "quarter")), ("2 кв. 2026", ("2026-Q2", "quarter")), ("Q4", ("0000-Q4", "quarter")),
    ("Москва", None), ("12", None),
])
def test_to_period(s, want):
    assert to_period(s) == want


def test_csv_semicolon_with_decimal_comma_and_cp1251(tmp_path):
    text = "Номер;Дата;Время решения, ч\nT-1;01.02.2026;6,3\nT-2;02.02.2026;12,5\nT-3;03.02.2026;0,8\n"
    assert sniff_delimiter(text) == ";"                       # по запятой строки тоже делятся ровно на 2
    p = tmp_path / "t.csv"
    p.write_bytes(text.encode("cp1251"))
    t = read_any(p).tables[0]
    assert t.columns == ["Номер", "Дата", "Время решения, ч"]
    kinds = {c.name: c.kind for c in t.profile.columns}
    assert kinds == {"Номер": "id", "Дата": "date", "Время решения, ч": "number"}


@pytest.mark.parametrize("data", [
    [{"Канал": "Партнёры", "Доля, %": 60}, {"Канал": "Прямые", "Доля, %": 40}],
    {"Канал": ["Партнёры", "Прямые"], "Доля, %": [60, 40]},
    {"columns": ["Канал", "Доля, %"], "data": [["Партнёры", 60], ["Прямые", 40]]},
    {"meta": {"v": 1}, "data": [{"Канал": "Партнёры", "Доля, %": 60}, {"Канал": "Прямые", "Доля, %": 40}]},
    [["Канал", "Доля, %"], ["Партнёры", 60], ["Прямые", 40]],
])
def test_json_shapes(tmp_path, data):
    p = tmp_path / "shares.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    t = read_any(p).tables[0]
    assert t.columns == ["Канал", "Доля, %"] and t.rows[0] == ["Партнёры", "60"]
    assert t.profile.shares == ["Доля, %"]


def test_tables_inside_text():
    text = ("Отчёт за год.\n\nРасходы по кварталам, млн ₽:\n\n| Статья | Q1 | Q2 |\n|---|---|---|\n"
            "| Персонал | 1 250,4 | 1 300,0 |\n| Прочее | 95,2 | 99,1 |\n\nВыводы ниже.\n\n"
            "Регион\tКлиенты\nЮг\t64\nУрал\t81\n")
    got = from_text(text, "report")
    md, tsv = got.tables
    assert md.title == "Расходы по кварталам, млн ₽" and md.unit == "млн ₽"
    assert md.profile.periods_in_header == ["Q1", "Q2"]
    assert next(c for c in md.profile.columns if c.name == "Q1").unit == "млн ₽"     # единица из подписи
    assert tsv.columns == ["Регион", "Клиенты"]
    assert "Отчёт за год." in got.prose and "| Персонал" not in got.prose


def test_excel_text_sheet_and_title_rows(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Данные"
    ws.append(["Продажи за 2026 год"])                        # строка-заголовок листа над таблицей
    ws.append(["Регион", "Выручка, млн ₽"])
    ws.append(["Юг", 41.5])
    ws.append(["Урал", 52.0])
    notes = wb.create_sheet("Методика")
    notes.append(["Выручка без НДС."])
    p = tmp_path / "sales.xlsx"
    wb.save(p)
    got = read_any(p)
    assert len(got.tables) == 1 and got.tables[0].columns == ["Регион", "Выручка, млн ₽"]
    assert got.tables[0].rows == [["Юг", "41.5"], ["Урал", "52"]]
    assert "Выручка без НДС." in got.prose and any("Методика" in n for n in got.notes)


def test_profile_kinds_missing_hierarchy_and_untypable():
    rows = [["Код", "Категория", "Услуга", "Цена, ₽", "Оценка"]]
    cats = {"Хранение": ["Диск", "Бэкап"], "Сети": ["VPN", "CDN"], "Базы": ["PostgreSQL", "Redis"]}
    k = 0
    for cat, svcs in cats.items():
        for svc in svcs:
            for size in range(4):
                k += 1
                rows.append([f"SVC-{k:04d}", cat, svc, str(100 * (size + 1) + k), "" if k % 6 == 0 else "н/д" if k % 7 == 0
                             else str(k % 10)])
    t = make_table("catalog", rows)
    pr = t.profile
    kinds = {c.name: c.kind for c in pr.columns}
    assert kinds == {"Код": "id", "Категория": "category", "Услуга": "category", "Цена, ₽": "number", "Оценка": "number"}
    assert ("Категория", "Услуга") in pr.hierarchy and pr.ids == ["Код"]
    score = next(c for c in pr.columns if c.name == "Оценка")
    assert score.missing == 7 and any("пропуски в «Оценка»" in n for n in pr.notes)
    assert make_table("text", [["Комментарий", "Автор"], ["Очень длинный отзыв о сервисе и поддержке, " * 2, "Иван"],
                               ["Другой длинный отзыв, совсем непохожий на первый текст ответа", "Пётр"]]
                      ).profile.measures == []


def test_stage2_pack_loads_everything(tmp_path):
    import importlib.util
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("gen", root / "scripts" / "make_stage2_pack.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    from deckgen.content.pack import load_pack
    pack = load_pack(gen.main(tmp_path / "pack"))
    assert len(pack.tables) == 7                              # json и таблица из txt тоже, лист «Методика» — нет
    by = {t.id: t.profile for t in pack.tables}
    assert by["monthly_metrics"].time_granularity == "month"
    assert by["acquisition_channels"].shares
    assert by["q4_costs_report"].periods_in_header == ["Q1", "Q2", "Q3", "Q4"]
    assert by["services_catalog"].size == "reference" and by["support_tickets"].ids == ["Номер"]
    assert "закрывающим документам" in pack.source_text and any("Методика" in n for n in pack.data_notes)
