"""Тексты слайда под слоты выбранного слайда-образца.

Схема ответа строится под конкретный образец: ключи — id фигур, списки — для списков и составных слотов
(ровно столько частей, сколько в образце). vLLM с guided decoding не может пропустить ключ или вернуть
лишний. После модели — детерминированная чистка: маркеры списка, id фактов, выдуманные цифры.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import BaseModel, Field, create_model

from ..content.grounding import numbers_in, source_numbers, strip_ungrounded
from ..content.textfix import sanitize, unwrap
from ..llm.client import ChatMessage, LLMClient, LLMError
from ..models import ContentPack, OutlineSlide, SlotRole, TemplateSlide, TextSlot
from ..prompts import PromptRegistry
from .variants import Variant

_ROLE_RU = {
    SlotRole.title: "заголовок слайда (вывод)", SlotRole.subtitle: "подзаголовок", SlotRole.heading: "заголовок элемента",
    SlotRole.body: "текст", SlotRole.bullets: "список (пункты)", SlotRole.number: "цифра-показатель с единицей",
    SlotRole.label: "короткая метка (дата/этап/тег)", SlotRole.name: "имя человека (только если есть в материалах)",
    SlotRole.caption: "подпись мелким шрифтом",
}
_WRITE = {SlotRole.title, SlotRole.subtitle, SlotRole.heading, SlotRole.body, SlotRole.bullets, SlotRole.number,
          SlotRole.label, SlotRole.name, SlotRole.caption}
_GLYPH = re.compile(r"^[\s•·▪◦●○\-–—*]+")
_REF = re.compile(r"\s*\[(?:f\d+|[a-z_]+\d*)\]", re.I)
_DEMO = re.compile(r"^(заголовок|подзаголовок|текст|основной текст|описание|пункт|lorem ipsum.*|имя фамилия|имя спикера.*|должность|"
                   r"название раздела|текст описания|дата|xx+%?|х+%?)$", re.I)


@dataclass
class SlotSpec:
    key: str
    slot: TextSlot
    label: str
    limit: str
    chars: int
    item: int | None
    demo: str
    n_bullets: int = 0
    hint: str = ""


def writable(t: TemplateSlide, keep_items: int) -> list[TextSlot]:
    out = []
    for s in t.texts:
        if s.role not in _WRITE:
            continue
        if s.item is not None and s.item >= keep_items:
            continue
        out.append(s)
    return out


def specs(t: TemplateSlide, keep_items: int, v: Variant) -> list[SlotSpec]:
    res = []
    for s in writable(t, keep_items):
        ratio = 1.0 if s.role in (SlotRole.title, SlotRole.number, SlotRole.label, SlotRole.name) else v.text_ratio
        chars = max(4, int(s.max_chars * ratio))
        if s.role == SlotRole.title:
            chars = min(int(chars * 1.15), 80)    # заголовок может уменьшиться на шаг шкалы
        demo = s.demo_text.replace("\n", " / ")[:40]
        hint = _hint(s)
        if s.parts and len(s.parts) > 1:
            parts = ", ".join(f"{_ROLE_RU.get(p.role, 'текст')} ≤{max(3, int(p.max_chars * (1 if p.role == SlotRole.number else v.text_ratio)))} зн."
                              for p in s.parts)
            res.append(SlotSpec(f"s{s.shape_id}", s, "составной", f"список из {len(s.parts)} частей: [{parts}]", chars, s.item, demo,
                                hint=hint))
        elif s.role == SlotRole.bullets:
            n = max(1, min(v.bullets_max, s.max_lines))
            per = max(20, min(110, chars // n))
            res.append(SlotSpec(f"s{s.shape_id}", s, _ROLE_RU[s.role], f"до {n} пунктов, каждый ≤{per} зн.", chars, s.item, demo, n,
                                hint=hint))
        else:
            res.append(SlotSpec(f"s{s.shape_id}", s, _ROLE_RU.get(s.role, "текст"), f"≤{chars} зн.", chars, s.item, demo,
                                hint=hint))
    return res


def _hint(s: TextSlot) -> str:
    """Что видит дизайнер и не видит модель: сколько строк помещается, лежит ли рядом графика шаблона."""
    out = []
    if s.role in (SlotRole.title, SlotRole.subtitle, SlotRole.heading) and s.size_pt >= 28:
        out.append(f"крупный кегль {s.size_pt:.0f} pt, строк не больше {max(1, min(2, s.max_lines))}")
    elif s.max_lines and s.role != SlotRole.bullets:
        out.append(f"строк помещается: {s.max_lines}")
    if s.limited:
        out.append("рядом графика шаблона — не длиннее образца" if s.demo_text.strip() else "рядом графика шаблона — лимит строгий")
    return ", ".join(out)


def schema_for(sp: list[SlotSpec]) -> type[BaseModel]:
    fields = {}
    for s in sp:
        if s.slot.parts and len(s.slot.parts) > 1:
            n = len(s.slot.parts)
            fields[s.key] = (list[str], Field(min_length=n, max_length=n))
        elif s.slot.role == SlotRole.bullets:
            fields[s.key] = (list[str], Field(min_length=1, max_length=max(1, s.n_bullets)))
        else:
            fields[s.key] = (str, ...)
    return create_model("SlideTexts", **fields)


def write_slide(o: OutlineSlide, t: TemplateSlide, keep_items: int, pack: ContentPack, v: Variant, deck: dict,
                llm: LLMClient | None, prompts: PromptRegistry | None, proof: bool = False) -> tuple[dict[str, list[str]], str]:
    """-> ({shape_id: [абзацы или части]}, 'llm'|'offline')"""
    sp = specs(t, keep_items, v)
    if not sp:
        return {}, "offline"
    raw: dict[str, list[str]] | None = None
    mode = "offline"
    if llm is not None and prompts is not None:
        try:
            facts = _facts_for(o, pack)
            prompt = prompts.render(
                "slide_writer", deck_title=deck["title"], purpose=pack.purpose.value, audience=pack.audience,
                language=pack.language, tone=pack.tone, position=o.index + 1, total=deck["total"],
                prev_title=deck["titles"][o.index - 1] if o.index > 0 else "—",
                next_title=deck["titles"][o.index + 1] if o.index + 1 < len(deck["titles"]) else "—",
                kind=o.kind.value, title=o.title, message=o.message, points=o.points, facts=facts,
                context=_context(o, pack), style_note=v.style_note, slots=[s.__dict__ for s in sp], n_items=keep_items,
            )
            ans = llm.complete_json([ChatMessage("user", prompt)], schema_for(sp), max_tokens=1600, temperature=0.3)
            raw = {s.slot.shape_id: _as_list(getattr(ans, s.key)) for s in sp}
            mode = "llm"
        except LLMError:
            raw = None
    if raw is None:
        raw = offline_texts(o, sp, pack)
    out = clean(raw, sp, pack, o)
    if proof and mode == "llm":
        out = proofread(o, out, sp, pack, llm, prompts)
    return _drop_filenames(out), mode


# имя файла данных («Support_tickets.csv») — служебное: на слайде ему место только в строке «Источник: …»
_FILENAME = re.compile(r"[\w\-.]+\.(?:csv|tsv|xlsx?|json|txt|md|docx?|pdf|pptx)\b", re.IGNORECASE)


def _drop_filenames(texts: dict[str, list[str]]) -> dict[str, list[str]]:
    out = {}
    for sid, vals in texts.items():
        clean_vals = []
        for v in vals:
            if v and _FILENAME.search(v) and not re.search(r"\w{3,}", _FILENAME.sub("", v)):
                v = ""                                   # весь текст — имя файла: слот пустой, фигура уйдёт
            clean_vals.append(v)
        out[sid] = clean_vals if any(x.strip() for x in clean_vals) else []
    return out


def proofread(o: OutlineSlide, texts: dict[str, list[str]], sp: list[SlotSpec], pack: ContentPack,
              llm: LLMClient | None, prompts: PromptRegistry | None) -> dict[str, list[str]]:
    """Корректура моделью: только орфография/пунктуация. Правка принимается, если цифры те же и текст
    почти не изменился (difflib ≥ 0,8) — корректор не может ни «улучшить» смысл, ни поменять число."""
    from difflib import SequenceMatcher
    if llm is None or prompts is None:
        return texts
    roles = {s.slot.shape_id: s.slot.role for s in sp}
    keys = {}
    for sid, vals in texts.items():
        if roles.get(sid) in (SlotRole.number, SlotRole.ordinal, SlotRole.name):
            continue
        for i, v in enumerate(vals):
            if v and len(v) >= 12 and re.search(r"[а-яё]", v, re.I):
                keys[f"k{len(keys)}"] = (sid, i, v)
    if not keys:
        return texts
    try:
        schema = create_model("Proofread", **{k: (str, ...) for k in keys})
        prompt = prompts.render("proofread", title=o.title, items=[{"key": k, "text": v} for k, (_, _, v) in keys.items()])
        ans = llm.complete_json([ChatMessage("user", prompt)], schema, max_tokens=1200, temperature=0.0)
    except LLMError:
        return texts
    out = {sid: list(vals) for sid, vals in texts.items()}
    for k, (sid, i, old) in keys.items():
        new = sanitize(str(getattr(ans, k, "") or "").strip(), pack.language or "ru")
        if roles.get(sid) == SlotRole.bullets:
            new = new.rstrip(";.")
        if new and new != old and numbers_in(new) == numbers_in(old)                 and SequenceMatcher(None, old.lower(), new.lower()).ratio() >= 0.8:
            out[sid][i] = new
    return out


def _as_list(v) -> list[str]:
    return [str(x) for x in v] if isinstance(v, list) else [str(v)]


def _facts_for(o: OutlineSlide, pack: ContentPack) -> list:
    ref = [f for f in pack.facts if f.id in o.fact_refs]
    rest = [f for f in pack.facts if f.id not in o.fact_refs]
    words = {w[:5] for w in re.findall(r"[а-яёa-z]{4,}", (o.title + " " + o.message + " " + " ".join(o.points)).lower())}
    rest.sort(key=lambda f: -len(words & {w[:5] for w in re.findall(r"[а-яёa-z]{4,}", f.text.lower())}))
    return (ref + rest)[:10]


def _context(o: OutlineSlide, pack: ContentPack, limit: int = 900) -> str:
    words = {w[:5] for w in re.findall(r"[а-яёa-z]{4,}", (o.title + " " + o.message + " " + " ".join(o.points)).lower())}
    sents = re.split(r"(?<=[.!?])\s+|\n+", unwrap(pack.brief))
    best = sorted(sents, key=lambda s: -len(words & {w[:5] for w in re.findall(r"[а-яёa-z]{4,}", s.lower())}))
    out, n = [], 0
    for s in best[:8]:
        if n + len(s) > limit:
            break
        out.append(s.strip())
        n += len(s)
    return " ".join(out)


def clean(raw: dict[str, list[str]], sp: list[SlotSpec], pack: ContentPack, o: OutlineSlide) -> dict[str, list[str]]:
    sources = source_numbers(pack)
    lang = pack.language or "ru"
    out: dict[str, list[str]] = {}
    seen: set[str] = set()
    heads: dict[int, list[str]] = {}             # заголовки карточек: текст карточки не должен их повторять
    for s in sp:
        vals = raw.get(s.slot.shape_id, [])
        res = []
        for i, val in enumerate(vals):
            txt = _REF.sub("", _GLYPH.sub("", str(val))).strip().strip("«»\"").strip()
            txt = re.sub(r"\*\*|__|`", "", txt)
            if _DEMO.match(txt):
                txt = ""
            part_role = s.slot.parts[i].role if s.slot.parts and i < len(s.slot.parts) else s.slot.role
            if part_role == SlotRole.number:
                txt = _grounded_number(txt, sources)
            elif txt and s.slot.role != SlotRole.title:
                txt = strip_ungrounded(txt, sources)
            txt = sanitize(txt, lang, sentence=part_role not in (SlotRole.number, SlotRole.ordinal))
            if s.slot.role == SlotRole.bullets:
                txt = txt.rstrip(";.")
            if part_role == SlotRole.heading:
                heads.setdefault(s.item if s.item is not None else -1, []).append(txt)
            elif part_role in (SlotRole.body, SlotRole.caption, SlotRole.bullets):
                txt = _drop_repeat(txt, heads.get(s.item if s.item is not None else -1, []), lang)
            res.append(txt)
        if s.slot.parts and len(s.slot.parts) > 1:
            res = _drop_prefix_parts(res)
        if s.slot.role == SlotRole.title:
            t = res[0] if res and res[0] else sanitize(o.title, lang)
            if [n for n in numbers_in(t) if n not in sources and float(n) > 12]:
                t = sanitize(o.title, lang)
            res = [t.rstrip(".")]
        key = " ".join(res).lower()
        if key.strip() and key in seen and s.slot.role not in (SlotRole.title, SlotRole.number):
            res = [""] * len(res)                # тот же текст уже есть на слайде (соседняя карточка, подпись)
        seen.add(key)
        if s.slot.role == SlotRole.bullets:     # пустые и повторные пункты списка
            uniq, keys = [], set()
            for r in res:
                if r and r.lower() not in keys:
                    uniq.append(r)
                    keys.add(r.lower())
            res = uniq
        out[s.slot.shape_id] = res
    return out


def _drop_prefix_parts(parts: list[str]) -> list[str]:
    """Части одной фигуры: «Руководители» + «Руководители продуктовых направлений…» — повтор в двух строках
    подряд. Следующая часть содержит всю мысль, поэтому пустеет короткая (пустая часть при сборке удаляется)."""
    parts = list(parts)
    for i, a in enumerate(parts):
        al = a.lower().rstrip(" .")
        if len(al) < 4:
            continue
        if any(b.lower().startswith(al) and len(b) > len(al) + 3 for b in parts[i + 1:]):
            parts[i] = ""
    return parts


def _drop_repeat(text: str, heads: list[str], lang: str) -> str:
    """Текст карточки начинается с её же заголовка («Скорость ответа» / «Скорость ответа выросла…») —
    убираем повтор; совпадает целиком — текст пустой."""
    low = text.lower()
    for h in heads:
        hl = h.lower().strip()
        if len(hl) < 4:
            continue
        if low.strip(" .") == hl.strip(" ."):
            return ""
        rest = text[len(hl):]
        # снимаем повтор только на границе фразы («Скорость ответа — выросла…»), иначе остаётся обрубок
        # из середины предложения («…месяца у трёх клиентов»): повтор лучше оборванного текста
        if low.startswith(hl) and len(rest) >= 15 and re.match(r"\s*[.:;—–-]", rest):
            return sanitize(rest.lstrip(" .,:;—–-"), lang)
    return text


def _grounded_number(text: str, sources: set[str]) -> str:
    nums = numbers_in(text)
    if not nums or nums[0] not in sources:
        return ""
    return text.replace(" ", " ") if len(text) <= 12 else text


# ----------------------------------------------------------------------------- без модели

def offline_texts(o: OutlineSlide, sp: list[SlotSpec], pack: ContentPack) -> dict[str, list[str]]:
    facts = {f.id: f for f in pack.facts}
    ofacts = [facts[r] for r in o.fact_refs if r in facts]
    points = o.points or ([o.message] if o.message else [])
    out: dict[str, list[str]] = {}
    loose = iter(ofacts or [f for f in pack.facts if numbers_in(f.text)])   # цифры вне карточек — по порядку
    free = _free_texts(o, sp, points)
    heads = {s.item: _cut(_card_heading(points[s.item]), s.chars) for s in sp       # заголовки карточек без цифры
             if s.slot.role == SlotRole.heading and s.item is not None and s.item < len(points)
             and not (s.item < len(ofacts))}
    whole = o.viz is not None and o.viz.kind != "cards"   # слайд с графиком: тезис целиком или никак

    def cut(text: str, limit: int) -> str:
        return (text if len(text) <= limit * 1.3 else "") if whole else _cut(text, limit)

    for s in sp:
        r, i = s.slot.role, s.item
        pt = points[i] if i is not None and i < len(points) else (points[0] if points and i is None else "")
        fact = ofacts[i] if i is not None and i < len(ofacts) else None
        if i is None and (r == SlotRole.number or (s.slot.parts and any(p.role == SlotRole.number for p in s.slot.parts))):
            fact = next(loose, None)
        if s.slot.parts and len(s.slot.parts) > 1 and i is None and s.slot.shape_id in free:
            # большой блок «заголовок + текст» вне карточек: первый пункт — заголовок, остальные — абзацы текста
            head, *rest = free[s.slot.shape_id]
            out[s.slot.shape_id] = [_cut(head if p.role == SlotRole.heading else "\n".join(rest) if rest else "",
                                         p.max_chars) for p in s.slot.parts]
        elif s.slot.parts and len(s.slot.parts) > 1:
            num = _fact_number(fact) if fact else ""
            parts = []
            for p in s.slot.parts:
                parts.append(num if p.role == SlotRole.number else _cut(_card_heading(pt) if p.role == SlotRole.heading
                                                                        else (_label(fact) if fact else pt), p.max_chars))
            out[s.slot.shape_id] = parts
        elif r == SlotRole.title:
            out[s.slot.shape_id] = [_cut(o.title, s.chars)]
        elif r == SlotRole.subtitle and i is None:
            out[s.slot.shape_id] = [cut(free.get(s.slot.shape_id, ""), s.chars)]
        elif r == SlotRole.subtitle:
            out[s.slot.shape_id] = [_cut(pt, s.chars)]
        elif r == SlotRole.heading:
            # у карточки с цифрой заголовок — сама цифра («68%», «40 с»), подпись под ней объясняет её
            out[s.slot.shape_id] = [_fact_number(fact) if fact and i is not None else heads.get(i) or _cut(_card_heading(pt), s.chars)]
        elif r == SlotRole.number:
            out[s.slot.shape_id] = [_fact_number(fact) if fact else ""]
        elif r == SlotRole.bullets:
            items = [p for p in points if p not in free.values()] if i is None else [pt]   # что уже в подписи — не повторяем
            lim = max(20, s.chars // max(1, s.n_bullets))
            got = [cut(p, lim) for p in items[: max(1, s.n_bullets)]]
            out[s.slot.shape_id] = [x for x in got if x] or ([""] if whole else got)
        elif r in (SlotRole.body, SlotRole.caption):
            src = pt if i is not None else free.get(s.slot.shape_id, "")
            h = heads.get(i) if i is not None else None
            if h and pt.startswith(h) and len(pt) > len(h) + 3:
                src = pt[len(h):].strip(" ,:;—–-")          # «Предлагать» / «ассистента текущим клиентам» — без повтора
            if fact and i is not None:
                src = _label(fact) if _shows_number(sp, i) else fact.text
            out[s.slot.shape_id] = [cut(src, s.chars)]
        elif r == SlotRole.label:
            out[s.slot.shape_id] = [f"Этап {i + 1}" if i is not None and o.kind.value == "process" else ""]
        else:
            out[s.slot.shape_id] = [""]
    return out


def _free_texts(o: OutlineSlide, sp: list[SlotSpec], points: list[str]) -> dict[str, str]:
    """Слоты вне карточек (подзаголовок, подпись, текст без номера элемента): каждому — свой текст, по одному разу.
    Раньше все такие слоты получали одну и ту же мысль слайда, обрезанную под разную длину («Мы запускаем»,
    «Мы запускаем AI-ассистента»…), и слайд повторял сам себя. Крупные слоты получают текст первыми; мысль слайда
    идёт, только если добавляет к заголовку больше пары слов; то, что не досталось никому, остаётся пустым."""
    in_items = {s.item for s in sp if s.item is not None}
    cands, seen = [], set()
    title_words = len(o.title.split())
    if o.message and len(o.message.split()) >= title_words + 3:
        cands.append(o.message)
    cands += [p for k, p in enumerate(points) if k not in in_items]
    uniq = []
    for c in cands:
        key = c.strip().lower()
        if key and key not in seen and key != o.title.strip().lower():
            seen.add(key)
            uniq.append(c)
    def composite(s) -> bool:
        return bool(s.slot.parts) and len(s.slot.parts) > 1 and {p.role for p in s.slot.parts} <= {SlotRole.heading,
                                                                                                 SlotRole.body}
    slots = sorted((s for s in sp if s.item is None and (composite(s) or not s.slot.parts or len(s.slot.parts) < 2)
                    and s.slot.role in (SlotRole.subtitle, SlotRole.body, SlotRole.caption)), key=lambda s: -s.chars)
    out: dict = {}
    for s in slots:
        if not uniq:
            break
        if composite(s):                         # «заголовок + текст» забирает все оставшиеся пункты
            out[s.slot.shape_id], uniq = uniq, []
        else:
            out[s.slot.shape_id] = uniq.pop(0)
    return out


_PRONOUN = {"мы", "я", "вы", "он", "она", "оно", "они", "это", "наш", "наша", "наше", "наши", "ваш", "ваша", "ваши"}


def _card_heading(text: str) -> str:
    """Заголовок карточки: цифра с единицей, если она есть в пункте («4 месяца»), иначе первые слова без
    местоимения в начале («Мы запускаем ассистента» -> «Запускаем ассистента»)."""
    m = re.search(_NUM_UNIT, text or "")
    if m and m.group(2):
        return m.group(0).strip()
    words = (text or "").split()
    while len(words) > 2 and words[0].lower().strip(",.:") in _PRONOUN:
        words = words[1:]
    t = " ".join(words)
    return _heading(t[:1].upper() + t[1:])


def _shows_number(sp: list, item: int) -> bool:
    return any(x.item == item and (x.slot.role in (SlotRole.number, SlotRole.heading)
                                   or any(p.role == SlotRole.number for p in x.slot.parts)) for x in sp)


def _label(fact) -> str:
    """Подпись к цифре факта: текст факта без самой цифры, чтобы в узкую подпись влез смысл, а не повтор
    («Время подготовки черновика письма сократилось с 12 до 4 минут» -> «Время подготовки черновика письма сократилось»)."""
    text = re.sub(r"\bс\s+\d[\d.,]*\s+до\s+", "", fact.text)
    want = numbers_in(str(fact.value)) if fact.value not in (None, "") else []
    for m in re.finditer(r"(?:\b(?:за|на|до|от|около|почти|более|менее|в среднем)\s+)?" + _NUM_UNIT, text):
        if m.group(1) and (not want or numbers_in(m.group(1)) == want[:1]):
            text = text[:m.start()] + " " + text[m.end():]
            break
    from .fitter import clean_tail
    text = re.sub(r"\s[—–]\s+(?=(?:на|в|за|к|по|у|с|до)\s)", " ", text)       # «экономия — на сотрудника»
    text = clean_tail(re.sub(r"\s+", " ", re.sub(r"\bв среднем\b", "", text)).strip(" ,;:—–-"))
    return sanitize(text[:1].upper() + text[1:]) if text else fact.text


def _heading(text: str) -> str:
    """Короткий заголовок карточки из пункта: до тире/двоеточия или первые слова, регистр слов сохраняется
    («NPS», «AI» не превращаются в «Nps», «ai»), без предлога в конце."""
    from .fitter import clean_tail, cut_tail
    text = re.sub(r"\s+", " ", text or "").strip()
    head = re.split(r"\s[—–-]\s|:\s|[.;!?](?:\s|$)", text, maxsplit=1)[0].strip()
    words = head.split()
    if len(words) > 4:
        # цифра на границе обрезки забирает единицу («Пилот длился 4 месяца»), иначе хвост без смысла снимается
        k = 4 if re.fullmatch(r"[\d.,]+", words[2]) else 3
        words = cut_tail(clean_tail(" ".join(words[:k])).split())
    res = clean_tail(" ".join(words)).strip(" ,;:«»\"()")
    return sanitize(res) if res else ""


_UNIT_WORD = {"часа": "ч", "часов": "ч", "час": "ч", "минут": "мин", "минуты": "мин", "минута": "мин",
              "секунд": "с", "секунды": "с", "процентов": "%", "процента": "%", "процент": "%"}
_NUM_UNIT = (r"(\d+(?:[.,]\d+)?)\s*(%|ч\b|час\w*|мин\w*|сек\w*|млн|млрд|тыс\.?|₽|раз\w*"
             r"|мес\w*|дн(?:я|ей|и)\b|недел\w*|лет\b|год(?:а|ов)?\b"
             r"|компани\w*|клиент\w*|сотрудник\w*|пользовател\w*|человек\b|чел\.)?")


def _fact_number(fact) -> str:
    """Цифра факта: сначала value/unit из материалов (они точные), текст — только если их нет.
    «Время ответа снизилось с 12 до 4 минут» при value=4 → «4 мин», а не первое число «12»."""
    if fact is None:
        return ""
    nums = list(re.finditer(_NUM_UNIT, fact.text))
    m = None
    if fact.value not in (None, ""):
        want = numbers_in(str(fact.value))
        m = next((x for x in nums if want and numbers_in(x.group(1)) == want[:1]), None)
        if m is None and want:
            unit = _UNIT_WORD.get((fact.unit or "").strip(), (fact.unit or "").strip())
            val = want[0].replace(".", ",")
            return val + unit if unit in ("%", "") else f"{val} {unit}"
    if m is None:
        if not nums:
            return ""
        # «с 12 до 4 минут», «12 → 4»: итог — последнее число изменения
        m = nums[-1] if re.search(r"\bс\s+\d[^.]*\bдо\s+\d|→|->", fact.text) else nums[0]
    unit = m.group(2) or (fact.unit or "").strip() or (nums[-1].group(2) if m is not nums[-1] else "") or ""
    unit = _UNIT_WORD.get(unit, unit)
    num = m.group(1).replace(".", ",")
    return f"{num} {unit}".strip() if unit and unit != "%" else num + unit


def _cut(text: str, limit: int) -> str:
    from .fitter import truncate_words
    full = re.sub(r"\s+", " ", text or "").strip()
    out = truncate_words(full, max(4, limit))
    if len(full.split()) >= 5 and len(out.split()) == 1 and not re.search(r"\d", out):    # заголовки (≤ 4 слов) — можно
        return ""                               # «Крупнейшая» от целой фразы — обрывок хуже пустого слота
    return out


# ----------------------------------------------------------------------------- сокращение

# окончания прилагательных/причастий: «партнёрской», «новую», «ключевых»
_ADJ_END = re.compile(r"[а-яё]{3,}(?:[ыиоа]й|[ая]я|[оеё]е|[ыи]е|[ыи]х|[ую]ю|ого|его|ому|ему|[ыи]ми|[ыи]м)$")
_WORD_EDGE = ",;:—–-«»\"()!?."


def no_dangling(short: str, full: str) -> str:
    """Сокращение модели оборвало фразу на прилагательном: «…на партнёрскую сеть» → «…партнёрской».
    Признак обрыва — в исходной фразе это прилагательное (та же основа) стояло перед словом, которого в
    сокращении нет. Такое прилагательное убираем: «Утвердите бюджет» лучше, чем «Утвердите бюджет партнёрской»."""
    from .fitter import clean_tail
    words = short.split()
    src = [w.strip(_WORD_EDGE).lower() for w in full.split()]
    while len(words) > 1:
        last = words[-1].strip(_WORD_EDGE).lower()
        if not _ADJ_END.fullmatch(last):
            break
        have = {w.strip(_WORD_EDGE).lower() for w in words}
        stem = last[:-2]
        if not any(w.startswith(stem) and _ADJ_END.fullmatch(w) and src[i + 1] not in have
                   for i, w in enumerate(src[:-1])):
            break
        words.pop()
    return clean_tail(" ".join(words)) if len(words) < len(short.split()) else short

def shorten(o: OutlineSlide, items: list[tuple[str, str, int]], llm: LLMClient | None,
            prompts: PromptRegistry | None) -> dict[str, str]:
    """items: [(shape_id, текст, лимит)] -> {shape_id: короче}"""
    if not items:
        return {}
    if llm is not None and prompts is not None:
        try:
            keys = [(f"s{sid}", sid, text, lim) for sid, text, lim in items]
            schema = create_model("Shorter", **{k: (str, ...) for k, *_ in keys})
            prompt = prompts.render("shorten", title=o.title,
                                    items=[{"key": k, "limit": lim, "length": len(text), "text": text} for k, _, text, lim in keys])
            ans = llm.complete_json([ChatMessage("user", prompt)], schema, max_tokens=800, temperature=0.2)
            return {sid: sanitize(no_dangling(str(getattr(ans, k)).strip(), text)) for k, sid, text, _ in keys}
        except LLMError:
            pass
    return {sid: sanitize(_cut(text, lim)) for sid, text, lim in items}
