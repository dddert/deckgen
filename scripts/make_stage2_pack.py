"""Контент-пакеты второго этапа: основной — 7 датасетов разной природы (как в ТЗ), и небольшой пример ключевых
показателей (карточки KPI — тип визуализации из ТЗ, которого нет среди семи природ данных).

Запуск: python scripts/make_stage2_pack.py [папка]   (по умолчанию data/content_packs/stage2_cloud_review
        и рядом data/content_packs/stage2_key_metrics)
Данные вымышленные, генерация детерминированная (seed 2026): пакет пересоздаётся байт в байт.

| файл                         | природа                     | формат и «грязь»                                            |
|------------------------------|-----------------------------|-------------------------------------------------------------|
| monthly_metrics.csv          | временной ряд (24 мес.)     | CSV «,», ISO-месяцы, сезонные провалы                       |
| regions.xlsx                 | сравнение категорий         | XLSX, второй лист — текст методики (не данные)              |
| acquisition_channels.json    | доли (сумма 100%)           | табличный JSON (список записей)                             |
| support_tickets.csv          | распределение (600 строк)   | CSV Excel-РФ: «;», десятичная запятая, выбросы до 300 ч     |
| services_catalog.xlsx        | справочник (240 строк)      | XLSX, иерархия категория → услуга                           |
| client_survey.csv            | пропуски + взаимосвязь      | CSV, пропуски тремя способами («», «н/д», «—»)              |
| q4_costs_report.txt          | таблица внутри текста       | TXT: абзацы + таблица с «|», разряды пробелами, «1 250,4»   |

Отдельный пример stage2_key_metrics:

| key_metrics.csv              | ключевые показатели (4)     | CSV «;», у каждой строки своя единица (%, дни, баллы, шт.)  |
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
import random
import sys
from pathlib import Path

from openpyxl import Workbook

SEED = 2026
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "content_packs" / "stage2_cloud_review"
OUT_KPI = ROOT / "data" / "content_packs" / "stage2_key_metrics"


FIXED_TIME = dt.datetime(2026, 12, 31, 12, 0, 0)


def save_xlsx(wb: Workbook, path: Path) -> None:
    """openpyxl пишет время сохранения в свойства книги и в даты записей zip — файл менялся бы при каждом запуске.
    Перепаковываем с фиксированными датами: пакет пересоздаётся байт в байт, git не видит ложных изменений."""
    import io
    import re
    import zipfile
    buf = io.BytesIO()
    wb.properties.created = FIXED_TIME
    wb.save(buf)
    stamp = FIXED_TIME.strftime("%Y-%m-%dT%H:%M:%SZ")
    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as src, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "docProps/core.xml":
                data = re.sub(rb"(<dcterms:modified[^>]*>)[^<]*", rb"\g<1>" + stamp.encode(), data)
            dst.writestr(zipfile.ZipInfo(item.filename, date_time=FIXED_TIME.timetuple()[:6]), data,
                         compress_type=zipfile.ZIP_DEFLATED)


def ru(x: float, nd: int = 1) -> str:
    """Число по-русски: десятичная запятая."""
    return f"{x:.{nd}f}".replace(".", ",")


def monthly_metrics(r: random.Random, d: Path) -> None:
    """Рост с сезонностью: январь и август проседают, к декабрю 2026 выручка примерно вдвое выше."""
    season = {1: 0.92, 2: 0.97, 3: 1.0, 4: 1.0, 5: 0.99, 6: 0.98, 7: 0.96, 8: 0.91, 9: 1.02, 10: 1.03, 11: 1.04, 12: 1.06}
    rows, active = [], 1180.0
    for k in range(24):
        y, m = 2025 + k // 12, k % 12 + 1
        active *= 1.031 + r.uniform(-0.006, 0.006)
        a = active * season[m]
        rev = a * 0.0262 * (1 + 0.004 * k) * r.uniform(0.98, 1.02)        # чек растёт медленно
        rows.append([f"{y}-{m:02d}", round(a), round(rev, 1)])
    with (d / "monthly_metrics.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Месяц", "Активные компании", "Выручка, млн ₽"])
        w.writerows(rows)


def regions(r: random.Random, d: Path) -> None:
    names = ["Москва", "Санкт-Петербург", "Центр", "Поволжье", "Урал", "Юг", "Сибирь", "Северо-Запад", "Дальний Восток"]
    base = [412, 168, 96, 88, 81, 64, 57, 31, 22]
    wb = Workbook()
    ws = wb.active
    ws.title = "Регионы"
    ws.append(["Регион", "Клиенты", "Выручка 2026, млн ₽", "Рост к 2025, %"])
    for n, c in zip(names, base):
        clients = c + r.randint(-4, 4)
        rev = clients * r.uniform(0.62, 0.81)
        growth = r.uniform(18, 46) if n not in ("Москва", "Санкт-Петербург") else r.uniform(9, 17)
        ws.append([n, clients, round(rev, 1), round(growth, 1)])
    notes = wb.create_sheet("Методика")
    notes.append(["Выручка — по закрывающим документам, без НДС."])
    notes.append(["Регион клиента — по юридическому адресу головной компании."])
    save_xlsx(wb, d / "regions.xlsx")


def channels(d: Path) -> None:
    data = [("Партнёры и интеграторы", 34), ("Прямые продажи", 27), ("Маркетплейс VK", 16),
            ("Конференции и мероприятия", 11), ("Рекомендации клиентов", 8), ("Прочее", 4)]
    recs = [{"Канал": k, "Доля новых клиентов, %": v} for k, v in data]
    (d / "acquisition_channels.json").write_text(json.dumps(recs, ensure_ascii=False, indent=2), encoding="utf-8")


def support_tickets(r: random.Random, d: Path) -> None:
    """Логнормальное время решения (медиана ≈ 6 ч) + редкие «зависшие» обращения на 5–12 суток."""
    prio = ["Низкий"] * 5 + ["Средний"] * 4 + ["Высокий"] * 2 + ["Критичный"]
    scale = {"Низкий": 1.35, "Средний": 1.0, "Высокий": 0.6, "Критичный": 0.3}
    rows = []
    for i in range(600):
        p = r.choice(prio)
        hours = math.exp(r.gauss(math.log(6.0), 0.85)) * scale[p]
        day = 1 + i * 364 // 600
        rows.append([f"T-{10001 + i}", f"{day % 28 + 1:02d}.{day // 31 % 12 + 1:02d}.2026", p, ru(max(0.2, hours))])
    for k in r.sample(range(600), 8):                       # выбросы: ждали ответа клиента / ошибка у вендора
        rows[k][3] = ru(r.uniform(120, 300))
    with (d / "support_tickets.csv").open("w", encoding="utf-8-sig", newline="") as f:   # так сохраняет Excel-РФ
        w = csv.writer(f, delimiter=";")
        w.writerow(["Номер", "Дата", "Приоритет", "Время решения, ч"])
        w.writerows(rows)


def services_catalog(r: random.Random, d: Path) -> None:
    tree = {
        "Вычисления": ["Виртуальная машина", "Выделенный сервер", "GPU-сервер", "Kubernetes-узел"],
        "Хранение": ["Объектное хранилище", "Блочный диск SSD", "Блочный диск HDD", "Резервное копирование"],
        "Базы данных": ["PostgreSQL", "MySQL", "Redis", "ClickHouse"],
        "Сети": ["Балансировщик", "Публичный IP", "VPN-шлюз", "CDN"],
        "AI-сервисы": ["Инференс LLM", "Распознавание речи", "Векторный поиск", "Обучение моделей"],
        "Безопасность": ["WAF", "Защита от DDoS", "Менеджер секретов", "Аудит доступа"],
    }
    base = {"Вычисления": 2400, "Хранение": 350, "Базы данных": 3100, "Сети": 900, "AI-сервисы": 7800, "Безопасность": 4200}
    sizes = ["S", "M", "L", "XL", "2XL", "4XL", "8XL", "16XL", "Мини", "Стандарт"]
    wb = Workbook()
    ws = wb.active
    ws.title = "Прайс"
    ws.append(["Код", "Категория", "Услуга", "Конфигурация", "Цена в месяц, ₽", "Единица"])
    n = 0
    for cat, services in tree.items():
        for svc in services:
            for k, size in enumerate(sizes):
                n += 1
                price = base[cat] * (1.55 ** min(k, 7)) * r.uniform(0.85, 1.15)
                unit = "за ТБ" if cat == "Хранение" else "за экземпляр"
                ws.append([f"SVC-{n:04d}", cat, svc, size, round(price, -1), unit])
    save_xlsx(wb, d / "services_catalog.xlsx")              # 6 × 4 × 10 = 240 строк


def client_survey(r: random.Random, d: Path) -> None:
    """Чем дольше внедрение, тем ниже оценка (r ≈ −0,6); пропуски — как в живой выгрузке анкеты."""
    inds = ["Ритейл", "Банки", "Промышленность", "Логистика", "IT", "Медицина", "Госсектор"]
    rows = []
    for i in range(180):
        ind = r.choice(inds)
        days = max(5, round(r.gauss(42 if ind != "Госсектор" else 75, 18)))
        score = 10.2 - days * 0.055 + r.gauss(0, 1.35)
        score = int(min(10, max(0, round(score))))
        users = int(math.exp(r.gauss(math.log(150), 1.0)))
        row = [f"Клиент {i + 1:03d}", ind, str(days), str(score), str(users)]
        if r.random() < 0.12:
            row[2] = r.choice(["", "н/д"])                  # срок внедрения не заполнен
        if r.random() < 0.08:
            row[3] = r.choice(["", "—"])                    # клиент не ответил на вопрос NPS
        rows.append(row)
    with (d / "client_survey.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Клиент", "Отрасль", "Срок внедрения, дней", "Оценка (0–10)", "Пользователей"])
        w.writerows(rows)


def costs_report(r: random.Random, d: Path) -> None:
    items = [("Инфраструктура", 1250.4), ("Персонал", 980.0), ("Лицензии ПО", 310.5), ("Маркетинг", 240.0), ("Прочее", 95.2)]
    lines = []
    for name, base in items:
        q = [base * (1 + 0.06 * k) * r.uniform(0.95, 1.05) for k in range(4)]
        if name == "Маркетинг":
            q[3] *= 1.6                                     # предновогодняя кампания
        lines.append(f"| {name:<15} | " + " | ".join(f"{_thousands(v):>9}" for v in q) + " |")
    text = (
        "Отчёт финансовой службы за 2026 год (выдержка)\n\n"
        "Расходы компании выросли вместе с клиентской базой. Основная статья — инфраструктура: мы расширили\n"
        "два дата-центра и закупили GPU-серверы под AI-сервисы. В четвёртом квартале маркетинг вырос\n"
        "из-за предновогодней кампании.\n\n"
        "Расходы по кварталам, млн ₽:\n\n"
        "| Статья          |        Q1 |        Q2 |        Q3 |        Q4 |\n"
        "|-----------------|-----------|-----------|-----------|-----------|\n"
        + "\n".join(lines) + "\n\n"
        "Цифры предварительные, до аудита годовой отчётности.\n"
    )
    (d / "q4_costs_report.txt").write_text(text, encoding="utf-8")


def key_metrics(d: Path) -> None:
    """4 итоговые цифры с разными единицами: столбцы их не сравнивают — это карточки ключевых показателей."""
    rows = [["Доступность платформы", "99,95", "%"], ["NPS клиентов", "47", ""],
            ["Среднее время подключения клиента", "3", "дня"], ["Сертифицированных партнёров", "118", ""]]
    with (d / "key_metrics.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Показатель", "Значение", "Единица"])
        w.writerows(rows)


def _thousands(v: float) -> str:
    s = f"{v:,.1f}".replace(",", " ").replace(".", ",")      # «1 250,4»
    return s


BRIEF = """---
id: stage2_cloud_review
title: ОблакоПро — итоги 2026 года
purpose: report
audience: Совет директоров и руководители направлений
language: ru
target_slides: 12
tone: деловой, выводы — цифрами, без маркетинговых штампов
must_include:
  - Рост выручки за два года
  - Сравнение регионов
  - Что делать в 2027 году
---
ОблакоПро — облачная платформа для бизнеса: вычисления, хранение, базы данных и AI-сервисы. Презентация
подводит итоги 2026 года для совета директоров и предлагает решения на 2027 год.

Покажите рост: как менялись число активных компаний и выручка по месяцам за 2025–2026 годы
(monthly_metrics.csv). Важно, во сколько раз выросла выручка к декабрю 2026 и есть ли сезонные провалы.

Сравните регионы по выручке и темпам роста (regions.xlsx): где мы сильнее всего и где растём быстрее рынка.

Покажите структуру новых клиентов по каналам привлечения (acquisition_channels.json): какая доля приходит
через партнёров.

Разберите качество поддержки: как распределено время решения обращений и сколько обращений решаются дольше
суток (support_tickets.csv).

Проверьте, связана ли скорость внедрения с оценкой клиентов (client_survey.csv). В анкете есть пропуски —
учтите, сколько ответов не заполнено.

Покажите структуру расходов по кварталам из отчёта финансовой службы (q4_costs_report.txt).

Прайс-лист услуг (services_catalog.xlsx) — справочно: не нужно выводить его целиком, достаточно показать,
из чего состоит линейка и в каком диапазоне цены по категориям.

Итог для совета директоров: что сработало в 2026 году и куда вкладываться в 2027 — расширение партнёрской сети
и сокращение сроков внедрения.
"""

CARD = """# Контент-пакет второго этапа: ОблакоПро — итоги 2026 года

Набор для проверки интерпретации данных (задание второй ступени VK Tech). Данные вымышленные, пересоздаются
командой `python scripts/make_stage2_pack.py` (seed 2026). Цели для каждого датасета сформулированы в
`brief.md` обычным текстом — как их написал бы пользователь.

| файл | природа данных | ожидаемая задача | что должен заметить сервис | ловушки |
|---|---|---|---|---|
| `monthly_metrics.csv` | временной ряд: 24 месяца, 2 метрики | динамика («покажите рост») | линия; две метрики разного масштаба — не на одной оси; вывод «выручка выросла в N раз», сезонные провалы в январе и августе | месяцы в формате `2025-01` |
| `regions.xlsx` | 9 регионов × 3 метрики | сравнение категорий («сравните регионы») | ранжированные столбцы/полосы; вывод о лидере и о самом быстром росте | второй лист «Методика» — текст, а не таблица |
| `acquisition_channels.json` | 6 долей, сумма 100% | структура долей | кольцо/круговая или 100%-столбец; вывод «треть клиентов — через партнёров» | JSON-список записей |
| `support_tickets.csv` | 600 значений одной метрики + категория | распределение | гистограмма (не линия по номерам обращений!); медиана, доля > 24 ч, выбросы до 300 ч | разделитель `;`, десятичная запятая, BOM |
| `client_survey.csv` | 180 анкет, 2 числовые метрики | взаимосвязь величин | диаграмма рассеяния; отрицательная связь (r ≈ −0,6); сообщить долю пропусков | пропуски тремя способами: пусто, `н/д`, `—` |
| `q4_costs_report.txt` | 5 статей × 4 квартала внутри текста | структура по периодам | накопительные столбцы по кварталам; рост маркетинга в Q4 | таблица в тексте, разряды пробелами, `1 250,4` |
| `services_catalog.xlsx` | справочник, 240 строк, иерархия | справочные значения | не выводить таблицу целиком: агрегировать (число услуг и диапазон цен по категориям) или разбить | 240 строк, иерархия категория → услуга |

Один и тот же пакет с разными шаблонами должен давать те же типы графиков в разном стиле.
"""


def main(out: Path = OUT) -> Path:
    r = random.Random(SEED)
    data = out / "data"
    data.mkdir(parents=True, exist_ok=True)
    monthly_metrics(r, data)
    regions(r, data)
    channels(data)
    support_tickets(r, data)
    services_catalog(r, data)
    client_survey(r, data)
    costs_report(r, data)
    (out / "brief.md").write_text(BRIEF, encoding="utf-8")
    (out / "README.md").write_text(CARD, encoding="utf-8")
    (out / "assets").mkdir(exist_ok=True)
    (out / "assets" / ".gitkeep").touch()
    return out


BRIEF_KPI = """---
id: stage2_key_metrics
title: ОблакоПро — ключевые показатели 2026
purpose: report
audience: Совет директоров
language: ru
target_slides: 4
tone: деловой, выводы — цифрами
---
Короткая сводка для совета директоров: ключевые показатели года (key_metrics.csv) — крупными цифрами на одном
слайде: доступность платформы, NPS, скорость подключения клиентов и число сертифицированных партнёров.
"""

CARD_KPI = """# Пример: ключевые показатели (карточки KPI)

Один датасет из 4 строк, у каждой строки своя единица: 99,95%, 47 (NPS), 3 дня, 118 партнёров. На одной оси
такие числа не сравнить, поэтому ожидаемая визуализация — карточки с крупной цифрой и подписью, а не столбцы.
Если в шаблоне есть образец-цифры на 4 карточки, используется он, иначе сервис рисует сетку карточек в зоне
графика образца. Пересоздаётся командой `python scripts/make_stage2_pack.py` вместе с основным набором.

| файл | природа данных | ожидаемая задача | ловушки |
|---|---|---|---|
| `key_metrics.csv` | 4 показателя, у каждого своя единица | ключевые показатели — карточки | разделитель `;`, пустые единицы, «99,95» нельзя округлять до 100 |
"""


def main_kpi(out: Path = OUT_KPI) -> Path:
    data = out / "data"
    data.mkdir(parents=True, exist_ok=True)
    key_metrics(data)
    (out / "brief.md").write_text(BRIEF_KPI, encoding="utf-8")
    (out / "README.md").write_text(CARD_KPI, encoding="utf-8")
    (out / "assets").mkdir(exist_ok=True)
    (out / "assets" / ".gitkeep").touch()
    return out


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(main(Path(sys.argv[1])))
    else:
        print(main(OUT))
        print(main_kpi(OUT_KPI))
