"""Контент-пакет второго этапа: генерируется воспроизводимо, и у данных есть те свойства, на которых проверяется
интерпретация (рост, лидер, сумма долей, выбросы, пропуски, связь величин, 200+ строк, таблица в тексте)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def _gen():
    spec = importlib.util.spec_from_file_location("make_stage2_pack", ROOT / "scripts" / "make_stage2_pack.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.main


def test_pack_is_reproducible(tmp_path):
    gen = _gen()
    a, b = gen(tmp_path / "a") / "data", gen(tmp_path / "b") / "data"
    names = sorted(p.name for p in a.iterdir())
    assert len(names) == 7
    assert all(hashlib.md5((a / n).read_bytes()).digest() == hashlib.md5((b / n).read_bytes()).digest() for n in names)


def test_datasets_have_declared_properties(tmp_path):
    d = _gen()(tmp_path / "p") / "data"
    m = pd.read_csv(d / "monthly_metrics.csv")
    assert len(m) == 24 and m["Выручка, млн ₽"].iloc[-1] / m["Выручка, млн ₽"].iloc[0] > 2

    regions = pd.read_excel(d / "regions.xlsx", sheet_name=None)
    assert list(regions) == ["Регионы", "Методика"]                       # второй лист — текст, не данные

    shares = pd.DataFrame(json.loads((d / "acquisition_channels.json").read_text(encoding="utf-8")))
    assert shares.iloc[:, 1].sum() == 100

    t = pd.read_csv(d / "support_tickets.csv", sep=";", decimal=",", encoding="utf-8-sig")
    h = t["Время решения, ч"]
    assert len(t) == 600 and 4 < h.median() < 9 and h.max() > 120         # длинный хвост и выбросы

    assert len(pd.read_excel(d / "services_catalog.xlsx")) >= 200

    s = pd.read_csv(d / "client_survey.csv", na_values=["н/д", "—"])
    assert 0.05 < s["Срок внедрения, дней"].isna().mean() < 0.2
    assert s["Срок внедрения, дней"].corr(s["Оценка (0–10)"]) < -0.4

    txt = (d / "q4_costs_report.txt").read_text(encoding="utf-8")
    assert "| Статья" in txt and "1 " in txt and txt.count("\n| ") >= 6     # таблица внутри текста, разряды пробелом


def test_kpi_example_is_separate(tmp_path):
    """Ключевые показатели — отдельный пример: основной набор остаётся 7 датасетов по ТЗ."""
    spec = importlib.util.spec_from_file_location("make_stage2_pack", ROOT / "scripts" / "make_stage2_pack.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    d = mod.main_kpi(tmp_path / "kpi") / "data"
    assert [p.name for p in d.iterdir()] == ["key_metrics.csv"]
    k = pd.read_csv(d / "key_metrics.csv", sep=";", decimal=",", keep_default_na=False)
    assert len(k) == 4 and k["Единица"].nunique() >= 3                 # разные единицы — карточки, не столбцы
