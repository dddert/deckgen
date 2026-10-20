"""Каркас колоды (planning): состав, порядок, заголовки-выводы, число элементов, данные для графиков.

Один короткий вызов модели на колоду; тексты пишет slide_writer параллельно по слайдам уже под
выбранный макет. Модель видит только те типы слайдов, которые реально есть в шаблоне, и числа
элементов, под которые есть макеты. Всё, что вернула модель, проверяется детерминированно.
Без модели (offline / сбой) каркас строит эвристика — колода собирается всегда.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from ..content.grounding import numbers_in, source_numbers
from ..content.textfix import sanitize, unwrap
from ..llm.client import ChatMessage, LLMClient, LLMError
from ..models import ContentPack, DataTable, Outline, OutlineSlide, SlideKind, TemplateModel, VizSpec
from ..prompts import PromptRegistry

_HINTS = {
    SlideKind.title: "титул", SlideKind.section: "разделитель раздела", SlideKind.agenda: "содержание",
    SlideKind.text: "заголовок + текст или список", SlideKind.two_columns: "две колонки текста",
    SlideKind.cards: "карточки-преимущества/аргументы", SlideKind.factoids: "крупные цифры с подписями",
    SlideKind.process: "шаги / этапы / таймлайн", SlideKind.table: "таблица данных", SlideKind.chart: "график по таблице",
    SlideKind.quote: "цитата", SlideKind.image: "иллюстрация + текст", SlideKind.team: "спикер / команда",
    SlideKind.cta: "призыв к действию / контакты", SlideKind.qa: "вопросы", SlideKind.thanks: "спасибо / финал",
}
_ITEM_KINDS = {SlideKind.cards, SlideKind.factoids, SlideKind.process, SlideKind.agenda, SlideKind.team}
# если в шаблоне нет нужного типа — чем заменить (порядок важен)
FALLBACK: dict[SlideKind, list[SlideKind]] = {
    SlideKind.factoids: [SlideKind.cards, SlideKind.text],
    SlideKind.cards: [SlideKind.two_columns, SlideKind.text, SlideKind.process],
    SlideKind.process: [SlideKind.cards, SlideKind.text],
    SlideKind.two_columns: [SlideKind.cards, SlideKind.text],
    SlideKind.chart: [SlideKind.image, SlideKind.table, SlideKind.text],
    SlideKind.table: [SlideKind.chart, SlideKind.text],
    SlideKind.agenda: [SlideKind.process, SlideKind.cards, SlideKind.text],
    SlideKind.section: [SlideKind.title, SlideKind.text],
    SlideKind.quote: [SlideKind.text, SlideKind.section],
    SlideKind.image: [SlideKind.text, SlideKind.cards],
    SlideKind.team: [SlideKind.cards, SlideKind.text],
    SlideKind.cta: [SlideKind.thanks, SlideKind.section, SlideKind.text, SlideKind.cards],   # решения — карточками
    SlideKind.qa: [SlideKind.thanks, SlideKind.section],
    SlideKind.thanks: [SlideKind.cta, SlideKind.section, SlideKind.title],
    SlideKind.text: [SlideKind.two_columns, SlideKind.cards],
}


class _SkTable(BaseModel):
    id: str
    title: str
    columns: list[str]
    rows: list[list[str]]


class _SkSlide(BaseModel):
    kind: str
    title: str
    message: str = ""
    n_items: int = 0
    points: list[str] = Field(default_factory=list)
    fact_refs: list[str] = Field(default_factory=list)
    data_ref: str | None = None
    chart_type: Literal["column", "bar", "line", "area", "pie", "doughnut"] | None = None
    image: str | None = None


class _Skeleton(BaseModel):
    title: str
    tables: list[_SkTable] = Field(default_factory=list)
    slides: list[_SkSlide]


# ----------------------------------------------------------------------------- каталог шаблона

def catalog(tm: TemplateModel) -> list[dict]:
    kinds: dict[SlideKind, set[int]] = {}
    for t in tm.usable():
        kinds.setdefault(t.kind, set())
        if t.n_items:
            kinds[t.kind].add(t.n_items)
    out = []
    for k, items in kinds.items():
        if k == SlideKind.other:
            continue
        out.append({"kind": k.value, "hint": _HINTS.get(k, k.value),
                    "items": ", ".join(str(n) for n in sorted(items)) if items and k in _ITEM_KINDS else ""})
    return out


def available_kinds(tm: TemplateModel) -> set[SlideKind]:
    return {t.kind for t in tm.usable()}


def resolve_kind(kind: SlideKind, avail: set[SlideKind]) -> SlideKind:
    if kind in avail:
        return kind
    for k in FALLBACK.get(kind, []):
        if k in avail:
            return k
    for k in (SlideKind.text, SlideKind.cards, SlideKind.two_columns, SlideKind.section, SlideKind.title):
        if k in avail:
            return k
    return next(iter(avail))


def item_counts(tm: TemplateModel, kind: SlideKind) -> list[int]:
    return sorted({t.n_items for t in tm.usable() if t.kind == kind and t.n_items})


# ----------------------------------------------------------------------------- LLM

def build_outline(pack: ContentPack, tm: TemplateModel, target: int, llm: LLMClient | None,
                  prompts: PromptRegistry | None, log=lambda m: None) -> Outline:
    if llm is not None and prompts is not None:
        from ..analytics.story import data_slides
        try:
            return _llm_outline(pack, tm, target, llm, prompts, data_slides(pack, llm, prompts, log))
        except LLMError as e:
            log(f"skeleton: модель недоступна или сломала JSON ({e}) — эвристический каркас")
    return heuristic_outline(pack, tm, target)


def merge_data(slides: list[OutlineSlide], dslides: list[OutlineSlide]) -> list[OutlineSlide]:
    """Каркас модели + аналитика: тип графика и данные — всегда из профиля (выбор не отдаётся модели), заголовок
    без цифр заменяется выводом, посчитанным по данным; датасеты, о которых модель забыла, — перед финалом."""
    by = {d.viz.data_ref: d for d in dslides if d.viz}
    twins = _pair_by_title(slides, [d for d in dslides if d.viz])
    seen: set[str] = set()
    dup: set[int] = set(twins)
    for i, s in enumerate(slides):
        d = by.get(s.viz.data_ref) if s.viz else None
        if d is None:
            continue
        if d.viz.data_ref in seen:            # модель сослалась на датасет второй раз — один датасет, один слайд
            dup.add(i)
            continue
        s.viz, s.kind = d.viz.model_copy(deep=True), d.kind
        s.title = d.title                     # вывод — из 2–3 посчитанных (UI переключает именно их)
        s.fact_refs = list(dict.fromkeys(s.fact_refs + d.fact_refs))
        # наблюдения по данным первыми; тезисы каркаса — только с цифрой (без неё это общие слова)
        extra = [p for p in s.points if re.search(r"\d", p)]
        keys, pts = set(), []
        for p in d.points + extra:
            k = re.sub(r"\W+", " ", p.lower()).strip()
            if k and k not in keys:
                keys.add(k)
                pts.append(p)
        s.points = pts[:5] or s.points
        s.message = s.message or d.message
        seen.add(d.viz.data_ref)
    slides = [s for i, s in enumerate(slides) if i not in dup]
    rest = [d for d in dslides if not d.viz or d.viz.data_ref not in seen]
    data_at = [i for i, s in enumerate(slides) if s.viz is not None]
    if data_at:                               # забытые моделью датасеты — к остальным данным, до выводов и призыва
        k = data_at[-1] + 1
    else:
        k = len(slides) - sum(1 for s in slides[-2:] if s.kind in (SlideKind.cta, SlideKind.thanks, SlideKind.qa))
    return slides[:k] + rest + slides[k:]


_NO_DATA = (SlideKind.title, SlideKind.section, SlideKind.agenda, SlideKind.thanks, SlideKind.qa, SlideKind.cta)


def _overlap_num(a: str, b: str) -> int:
    """Общие слова и числа: «Расходы выросли на 22% за год» и «…на 22% с Q1 по Q4» — один вывод."""
    na = {x.replace(",", ".") for x in re.findall(r"\d+(?:[.,]\d+)?", a)}
    nb = {x.replace(",", ".") for x in re.findall(r"\d+(?:[.,]\d+)?", b)}
    return _overlap(a, b) + len(na & nb)


def _pair_by_title(slides: list[OutlineSlide], dslides: list[OutlineSlide]) -> set[int]:
    """Модель часто пишет слайд про датасет, не сославшись на него: «Линейка из 240 позиций…» карточками или
    второй слайд «Выручка выросла в 2,6 раза» фактоидами рядом со слайдом-графиком. Близкий по словам слайд
    без данных получает датасет; если датасет уже на своём слайде — это двойник, он убирается."""
    used = {s.viz.data_ref for s in slides if s.viz}
    twins: set[int] = set()
    for i, s in enumerate(slides):
        if s.viz is not None or s.kind in _NO_DATA:
            continue
        best, score = None, 0
        for d in dslides:
            sc = max(_overlap_num(s.title, t) for t in (d.viz.titles or [d.title]))
            shared = set(s.fact_refs) & set(d.fact_refs)     # цифры слайда — факты этого датасета
            if len(shared) >= 2 and len(shared) >= 0.5 * len(s.fact_refs):
                sc = max(sc, 3 + len(shared))
            if sc > score:
                best, score = d, sc
        if best is None or score < 3:
            continue
        if best.viz.data_ref in used:
            twins.add(i)                      # двойник слайда с графиком
        else:
            s.viz = VizSpec(kind=best.viz.kind, data_ref=best.viz.data_ref)
            used.add(best.viz.data_ref)
    return twins


def _llm_outline(pack: ContentPack, tm: TemplateModel, target: int, llm: LLMClient, prompts: PromptRegistry,
                 dslides: list[OutlineSlide] | None = None) -> Outline:
    prompt = prompts.render(
        "skeleton", purpose=pack.purpose.value, audience=pack.audience, language=pack.language,
        target_slides=target, must_include=pack.must_include, brief=pack.brief[:7000],
        facts=pack.facts[:40], tables=pack.tables[:10], catalog=catalog(tm),
    )
    sk = llm.complete_json([ChatMessage("user", prompt)], _Skeleton, max_tokens=3500, temperature=0.4)
    sources = source_numbers(pack)
    for t in sk.tables:                     # таблица из текста — только если все её числа есть в тексте
        nums = [n for r in t.rows for c in r for n in numbers_in(str(c))]
        if t.rows and t.columns and nums and all(n in sources for n in nums) and t.id not in {x.id for x in pack.tables}:
            pack.tables.append(DataTable(id=t.id, title=t.title, columns=t.columns, rows=t.rows, source="text"))
    slides = []
    for s in sk.slides:
        try:
            kind = SlideKind(s.kind)
        except ValueError:
            kind = SlideKind.text
        viz = None
        if s.data_ref and any(t.id == s.data_ref for t in pack.tables):
            viz = VizSpec(kind="table" if kind == SlideKind.table else "chart", data_ref=s.data_ref, chart_type=s.chart_type)
        slides.append(OutlineSlide(kind=kind, title=s.title.strip().rstrip("."), message=s.message, n_items=s.n_items,
                                   points=[p for p in s.points if p.strip()][:8], viz=viz,
                                   fact_refs=[f for f in s.fact_refs if any(x.id == f for x in pack.facts)],
                                   image=s.image))
    out = Outline(title=sk.title or pack.title, slides=merge_data(slides, dslides or []), language=pack.language,
                  prompt_versions=prompts.versions(), source="llm")
    return normalize(out, pack, tm, target)


# ----------------------------------------------------------------------------- проверка каркаса

def normalize(o: Outline, pack: ContentPack, tm: TemplateModel, target: int) -> Outline:
    avail = available_kinds(tm)
    used_tables = set()
    for s in o.slides:
        if s.kind in (SlideKind.chart, SlideKind.table) and s.viz is None:
            free = [t for t in pack.tables if t.id not in used_tables]
            if free:
                s.viz = VizSpec(kind="table" if s.kind == SlideKind.table else "chart", data_ref=free[0].id)
            else:
                s.kind = SlideKind.cards if s.points else SlideKind.text
        if s.viz is not None:
            used_tables.add(s.viz.data_ref)
        if s.viz is not None and s.viz.kind == "cards":       # ключевые показатели — слайд-цифры, не график
            k = len(s.viz.cards) or s.n_items or len(s.points)
            if any(c >= k for c in item_counts(tm, SlideKind.factoids)):
                s.kind = SlideKind.factoids                    # карточки дизайнера, если их хватает на все цифры
            else:                                              # иначе — своя сетка карточек на месте графика
                s.kind = _viz_kind(SlideKind.chart, avail)
                s.points, s.message, s.n_items = [], "", 0
        elif s.viz is not None:
            s.kind = _viz_kind(s.kind if s.kind in (SlideKind.chart, SlideKind.table) else SlideKind.chart, avail)
        else:
            s.kind = resolve_kind(s.kind, avail)
        counts = item_counts(tm, s.kind)
        if counts:
            want = s.n_items or len(s.points) or counts[0]
            s.n_items = min(counts, key=lambda c: (c < want, abs(c - want)))
            if len(s.points) > s.n_items:
                s.points = s.points[: s.n_items]
        else:
            s.n_items = 0
    if o.slides and o.slides[0].kind != SlideKind.title and SlideKind.title in avail:
        o.slides.insert(0, OutlineSlide(kind=SlideKind.title, title=o.title, points=[pack.audience or ""]))
    if SlideKind.thanks in avail and (not o.slides or o.slides[-1].kind != SlideKind.thanks):
        o.slides.append(OutlineSlide(kind=SlideKind.thanks, title="Спасибо за внимание" if pack.language == "ru" else "Thank you"))
    # лимит объёма: убираем лишние слайды из середины (разделители — первыми)
    while len(o.slides) > target + 2:
        mid = [i for i, s in enumerate(o.slides[1:-1], start=1)]
        sec = [i for i in mid if o.slides[i].kind == SlideKind.section]
        plain = [i for i in mid if o.slides[i].viz is None]          # датасеты не теряем: их слайды — последними
        o.slides.pop(sec[-1] if sec else plain[-1] if plain else mid[-1])
    lang = pack.language or "ru"
    o.title = sanitize(o.title, lang)
    for i, s in enumerate(o.slides):
        s.index = i
        s.title = sanitize(s.title, lang).rstrip(".")
        s.message = sanitize(s.message, lang) if s.message else s.message
        s.points = [p for p in (sanitize(x, lang) for x in s.points) if p]
    return o


def _viz_kind(kind: SlideKind, avail: set[SlideKind]) -> SlideKind:
    for k in ([kind] if kind in (SlideKind.chart, SlideKind.table) else []) + [SlideKind.chart, SlideKind.table, SlideKind.image, SlideKind.text]:
        if k in avail:
            return k
    return resolve_kind(SlideKind.text, avail)


# ----------------------------------------------------------------------------- эвристика (без модели)

def _sentences(text: str) -> list[str]:
    s = re.split(r"(?<=[.!?…])\s+|\n+", unwrap(text))     # жёсткие переносы брифа — не границы предложений
    return [x.strip(" -•*#\t") for x in s if len(x.strip()) > 20]


def _short(text: str, words: int = 9) -> str:
    """Короткая фраза без многоточия: первая смысловая часть предложения или первые слова без хвоста-предлога."""
    from ..composing.fitter import clean_tail
    t = re.sub(r"\s+", " ", text).strip().rstrip(".")
    t = t[:1].upper() + t[1:]                        # «дорожная карта» из списка тем -> «Дорожная карта»
    w = t.split(" ")
    if len(w) <= words:
        return t
    for sep in (" — ", ": ", "; ", ", ", " – "):
        head = t.split(sep)[0]
        if 2 <= len(head.split()) <= words:
            return clean_tail(head)
    return clean_tail(" ".join(w[:words]))


# предложения брифа о самой презентации, а не о продукте: на слайды как содержание не идут
_META = re.compile(r"^(?:(?:цель|задача)\s+(?:презентации|выступления|доклада|встречи)|(?:ключевые\s+)?темы|разделы"
                   r"|аудитория|структура|план\s+презентации|в\s+презентации|презентаци[яи]\s)", re.I)
_CTA = re.compile(r"призыв|следующ\w*\s+шаг|подключ|предлага|просим|решени|запишит|свяжит|куда вкладыва|что делать"
                  r"|рекомендуем|предлагаем", re.I)
# указания пользователя к данным («Покажите рост… (monthly_metrics.csv)») — цели для аналитики, а не текст слайда
_DIRECTIVE = re.compile(r"^(?:покажите|сравните|разберите|проверьте|опишите|постройте|добавьте|учтите|приведите|"
                        r"сделайте|оцените|посчитайте|выведите|отразите|продемонстрируйте)", re.I)
_DATA_FILE = re.compile(r"[\w-]+\.(?:csv|tsv|xlsx|xls|json|txt|md)(?!\w)", re.I)


def _is_meta(x: str, goals: set[str] | None = None) -> bool:
    return bool(_META.match(x) or _DIRECTIVE.match(x) or _DATA_FILE.search(x) or (goals and x in goals))


def _goal_sentences(brief: str) -> set[str]:
    """Абзац с указанием к данным («Покажите рост… (file.csv). Важно, во сколько раз…») — целиком цели аналитики."""
    out: set[str] = set()
    for para in re.split(r"\n\s*\n", unwrap(brief or "")):
        sents = _sentences(para)
        if any(_DIRECTIVE.match(s) or _DATA_FILE.search(s) for s in sents):
            out |= set(sents)
    return out


def heuristic_outline(pack: ContentPack, tm: TemplateModel, target: int) -> Outline:
    avail = available_kinds(tm)
    from ..analytics.story import data_slides
    dslides = data_slides(pack)                 # датасеты -> слайды с выбранным графиком и выводом (+ производные факты)
    sents = _sentences(pack.brief)
    goals = _goal_sentences(pack.brief)
    meta = [x for x in sents if _is_meta(x, goals)]
    body = [x for x in sents if not _is_meta(x, goals)]
    goal = next((x for x in meta if re.match(r"(?:цель|задача)", x, re.I)), "")
    from ..analytics.story import is_data_fact
    own = [f for f in pack.facts if not is_data_fact(f)]      # факты из датасетов — на слайдах данных
    facts = [f for f in own if numbers_in(f.text) and not _is_meta(f.text, goals) and not _CTA.search(f.text)]
    used: set[str] = set()                      # каждое предложение/факт — на одном слайде, без повторов

    def take(items: list[str]) -> list[str]:
        out = [x for x in items if x not in used]
        used.update(out)
        return out

    slides: list[OutlineSlide] = [OutlineSlide(kind=SlideKind.title, title=pack.title,
                                               points=[pack.audience or (body[0] if body else "")])]
    topics = list(pack.must_include) or _topics(pack.brief) or [_short(x, 6) for x in body[1:5]]
    if len(topics) >= 3 and SlideKind.agenda in avail:
        slides.append(OutlineSlide(kind=SlideKind.agenda, title="Содержание", points=topics[:6], n_items=min(6, len(topics))))
    cta_topic = next((t for t in topics if _CTA.search(t)), None)
    topics = [t for t in topics if t is not cta_topic]
    if body:
        intro = take([x for x in body if not _CTA.search(x)][:4])   # призыв — финальному слайду
        extra = take([f.text for f in pack.facts if not numbers_in(f.text)][: max(0, 4 - len(intro))])   # описательные факты
        points = (intro[1:] + extra) or intro
        slides.append(OutlineSlide(kind=SlideKind.cards, title=_short(intro[0]), message=intro[0],
                                   points=[_short(x, 12) for x in points[:3]], n_items=min(3, len(points))))
    fcounts = item_counts(tm, SlideKind.factoids)
    for chunk in [facts[i:i + 3] for i in range(0, min(len(facts), 9), 3)]:
        # неполная тройка — только если в шаблоне есть макет ровно на столько цифр: растягивать 2 цифры на макет
        # из трёх опасно (на таймлайнах вместе с карточкой едет линия шкалы)
        if len(chunk) == 3 or (len(chunk) == 2 and (not fcounts or 2 in fcounts)):
            used.update(f.text for f in chunk)
            slides.append(OutlineSlide(kind=SlideKind.factoids, title=_short(chunk[0].text, 12), message=chunk[0].text,
                                       points=[f.text for f in chunk], fact_refs=[f.id for f in chunk], n_items=len(chunk)))
    slides += dslides
    pool = body + [f.text for f in own if not _is_meta(f.text, goals)]
    thin: list[tuple[str, list[str]]] = []      # темы, по которым материала на один пункт или нет совсем
    for topic in topics[:4]:
        rel = take([x for x in sorted(pool, key=lambda x: -_overlap(topic, x)) if _overlap(topic, x) > 0][:3])
        if len(rel) < 2:
            thin.append((topic, rel))
            continue
        refs = [f.id for f in pack.facts if f.text in rel]
        slides.append(OutlineSlide(kind=SlideKind.cards, title=_short(topic, 8), message=rel[0],
                                   points=[_short(x, 12) for x in rel], fact_refs=refs, n_items=len(rel)))
    steps = _clauses(goal) + [y for x in take([x for x in pool if _CTA.search(x)]) for y in _actions(x)]
    for x in (x for _, rel in thin for x in rel):
        if _overlap(" ".join(steps), x) > 0 and all(_overlap(x, y) < 3 for y in steps):   # не повтор шага другими словами
            steps.append(x)
    cta_title = _short(cta_topic.split(" — ")[-1] if cta_topic else (steps[0] if steps else "Следующие шаги"), 8)
    steps = list(dict.fromkeys(steps))
    # без макета призыва шаги — карточки (по шагу на карточку): текстовый макет шаблона бывает на 12 знаков
    cta_kind = (SlideKind.cta if SlideKind.cta in avail else
                SlideKind.cards if len(steps) >= 2 and SlideKind.cards in avail else SlideKind.text)
    slides.append(OutlineSlide(kind=cta_kind, title=cta_title, message=steps[0] if steps else "",
                               points=[_short(x, 12) for x in steps[:3]], n_items=min(3, len(steps))))
    # тонкая тема из обязательных — разделитель перед самым близким по смыслу слайдом: тема раскрыта его содержанием,
    # а не пустым слайдом с одним пунктом (такой аудит удалил бы, и обязательная тема пропала бы из колоды)
    # без макета-разделителя — тема становится заголовком этого слайда (если это не призыв к действию)
    for topic, rel in thin:
        text = " ".join([topic] + rel)
        score = [_overlap(text, " ".join([x.title, x.viz.goal or "" if x.viz else ""] + x.points)) if x.kind not in (SlideKind.title, SlideKind.agenda,
                 SlideKind.section) else 0 for x in slides]
        best = max(range(len(slides)), key=lambda i: (score[i], i))
        if not score[best]:
            continue
        if SlideKind.section in avail:
            slides.insert(best, OutlineSlide(kind=SlideKind.section, title=_short(topic, 8)))
        elif best != len(slides) - 1 and slides[best].viz is None:   # вывод по данным тему уже раскрывает
            slides[best].title = _short(topic, 8)
    o = Outline(title=pack.title, slides=slides, language=pack.language, source="offline")
    return normalize(o, pack, tm, target)


def _actions(sentence: str) -> list[str]:
    """«Итог для совета директоров: … куда вкладываться — расширение партнёрской сети и сокращение сроков» ->
    [«Расширение партнёрской сети», «Сокращение сроков внедрения»]: сами шаги, без вводной части."""
    tail = re.split(r"\s[—–]\s|:\s", sentence.rstrip("."))[-1]
    parts = [p.strip(" ,") for p in re.split(r",\s*|\s+и\s+", tail) if len(p.split()) >= 2]
    if len(parts) >= 2 and tail != sentence.rstrip("."):
        return [p[:1].upper() + p[1:] for p in parts]
    return [sentence]


def _clauses(goal: str) -> list[str]:
    """«Цель презентации — убедить менеджеров предлагать ассистента и получить решение о расширении беты» ->
    [«Предлагать ассистента…», «Получить решение…»]: что сделать после презентации."""
    if not goal:
        return []
    rest = re.split(r"\s[—–-]\s|:\s", goal, maxsplit=1)[-1].rstrip(".")
    rest = re.sub(r"^(?:убедить|попросить|призвать)\s+[^,]+?\s+(?=[а-яё]+ть\b)", "", rest, flags=re.I)
    parts = [x.strip(" ,") for x in re.split(r",\s*|\s+и\s+(?=[а-яё]+ть\b)", rest) if len(x.split()) >= 2]
    return [x[:1].upper() + x[1:] for x in parts]


def _topics(text: str) -> list[str]:
    m = re.search(r"(?:ключевые темы|темы|разделы)\s*:\s*([^\n]+)", text, re.I)
    if m:
        return [t.strip(" .") for t in re.split(r",|;", m.group(1)) if t.strip()][:6]
    heads = re.findall(r"^#+\s*(.+)$", text, re.M)
    return heads[:6]


def _overlap(a: str, b: str) -> int:
    sa = {w[:5] for w in re.findall(r"[а-яёa-z0-9]{4,}", a.lower())}
    sb = {w[:5] for w in re.findall(r"[а-яёa-z0-9]{4,}", b.lower())}
    return len(sa & sb)


def _table_title(t: DataTable) -> str:
    try:
        col = t.columns[1]
        vals = [float(str(r[1]).replace(",", ".").replace(" ", "")) for r in t.rows]
        if len(vals) >= 2 and vals[-1] > vals[0] * 1.2:
            return f"{col}: рост с {_fmt(vals[0])} до {_fmt(vals[-1])}"
        top = max(range(len(vals)), key=lambda i: vals[i])
        return f"{col}: лидер — {t.rows[top][0]}"
    except (ValueError, IndexError):
        return t.title.capitalize()


def _table_caption(t: DataTable) -> str:
    """Подпись к графику из самих данных — только значения таблицы, без вычисленных цифр (их нет в источниках,
    и сверка цифр их бы вырезала): начало и конец ряда или два лидера."""
    try:
        col = t.columns[1]
        vals = [float(str(r[1]).replace(",", ".").replace(" ", "")) for r in t.rows]
        unit = "%" if "%" in col else ""
        if len(vals) >= 2 and vals[-1] > vals[0] * 1.2:
            return f"{t.rows[0][0]} — {_fmt(vals[0])}{unit}; {t.rows[-1][0]} — {_fmt(vals[-1])}{unit}"
        top = sorted(range(len(vals)), key=lambda i: -vals[i])[:2]
        return "; ".join(f"{t.rows[i][0]} — {_fmt(vals[i])}{unit}" for i in top)   # обрезка — между парами
    except (ValueError, IndexError):
        return ""


def _fmt(v: float) -> str:
    return str(int(v)) if v.is_integer() else f"{v:.1f}".replace(".", ",")
