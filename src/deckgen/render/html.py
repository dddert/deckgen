"""Готовый .pptx -> один самодостаточный .html (текст — текстом, графики — inline SVG, картинки — base64).

Рендерится из итогового файла тем же ридером, что и аудит: фон слайда/макета/мастера, декор макета,
фигуры с заливками/градиентами/скруглениями, текст с кеглями и цветами шаблона, таблицы, графики.
Открывается офлайн в Chrome / Firefox / Safari / Яндекс Браузере; ← → листают, F — на весь экран.
"""
from __future__ import annotations

import base64
import html
import io
import json
import math
import re
from pathlib import Path

from ..composing.notes import with_transition
from ..models import ChartSpec, DeckPlan, DesignSystem
from ..ooxml.reader import PresentationReader, RShape
from ..parsing.fonts import ASSET_FONTS

W_PX = 1280
FALLBACK = "\"Segoe UI\",Arial,sans-serif"


class _Img:
    def __init__(self, reader: PresentationReader, max_px: int):
        self.reader, self.max_px, self.cache = reader, max_px, {}
        self.parts = {str(p.partname).lstrip("/"): p for p in reader.prs.part.package.iter_parts()}

    def uri(self, partname: str) -> str | None:
        if partname in self.cache:
            return self.cache[partname]
        part = self.parts.get(partname)
        if part is None:
            return None
        try:
            from PIL import Image
            with Image.open(io.BytesIO(part.blob)) as im:
                alpha = im.mode in ("RGBA", "LA", "P")
                im = im.convert("RGBA" if alpha else "RGB")
                if max(im.size) > self.max_px:
                    k = self.max_px / max(im.size)
                    im = im.resize((int(im.width * k), int(im.height * k)))
                buf = io.BytesIO()
                if alpha:
                    im.save(buf, "PNG", optimize=True)
                    mime = "image/png"
                else:
                    im.save(buf, "JPEG", quality=85)
                    mime = "image/jpeg"
            uri = f"data:{mime};base64,{base64.b64encode(buf.getvalue()).decode()}"
        except Exception:  # noqa: BLE001 — EMF/SVG и пр.
            uri = None
        self.cache[partname] = uri
        return uri


def write_html(pptx: Path, plan: DeckPlan, design: DesignSystem, out: Path, max_img_px: int = 1600) -> Path:
    reader = PresentationReader(pptx)
    H_PX = int(W_PX * reader.slide_h_in / reader.slide_w_in)
    px_in = W_PX / reader.slide_w_in
    imgs = _Img(reader, max_img_px)
    fonts_css = _font_faces(design)
    fam = "".join(f"\"{f.replace(chr(34), '')}\"," for f in design.fonts[:2]) + FALLBACK   # в <style> сущности не раскрываются
    parts = [f"<!doctype html><html lang='ru'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
             f"<title>{html.escape(plan.slides[0].title if plan.slides else plan.deck_id)}</title><style>{fonts_css}"
             f"html,body{{margin:0;background:#1d1f23;font-family:{fam};font-kerning:normal;-webkit-font-smoothing:antialiased}}"
             f"{_VIEWER_CSS.replace('%W%', str(W_PX)).replace('%H%', str(H_PX))}"
             f".el{{position:absolute;box-sizing:border-box}}.tx{{display:flex;flex-direction:column;overflow:visible}}"
             f".tx p{{margin:0;white-space:pre-wrap;word-wrap:break-word}}"
             f"table.t{{border-collapse:collapse;width:100%;height:100%}}table.t td{{padding:4px 8px;border-bottom:1px solid #8884}}"
             f"</style></head><body><div class='deck'>"]
    for i, rs in enumerate(reader.slides()):
        bg = _bg_css(rs.background, imgs)
        parts.append(f"<section class='slide' id='s{i + 1}' style='{bg}'>")
        for s in reader.read_decor(i):
            parts.append(_shape(s, px_in, W_PX, H_PX, imgs, None))
        ps = plan.slides[i] if i < len(plan.slides) else None
        for s in rs.shapes:
            chart = ps.visual.chart if (ps and ps.visual and s.kind == "frame" and s.chart_part) else None
            fg = "#" + ps.visual.text_color if (chart is not None and ps.visual.text_color) else "#888"
            parts.append(_shape(s, px_in, W_PX, H_PX, imgs, chart, fg, ps.visual.font_size if chart is not None else None))
        parts.append("</section>")
    notes = [with_transition(ps.notes, plan.slides[k + 1].title if k + 1 < len(plan.slides) else None) or ""
             if ps.notes is not None else "" for k, ps in enumerate(plan.slides)]
    notes_js = json.dumps(notes, ensure_ascii=False).replace("</", "<" + chr(92) + "/")   # не закрыть <script> текстом
    parts.append("</div><div class='hud'><span id='num'></span>"
                 "<button id='notesbtn' type='button' aria-pressed='false'>Заметки (N)</button>"
                 "<button id='mode' type='button'>Показ (P)</button></div>"
                 "<aside class='notes' id='notes' aria-live='polite'></aside>"
                 "<div class='bar' id='bar'></div><script>const NOTES=" + notes_js + ";"
                 + _VIEWER_JS.replace("%W%", str(W_PX)).replace("%H%", str(H_PX)) + "</script></body></html>")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(p for p in parts if p), encoding="utf-8")
    return out


# Два режима просмотра (по образцу zarazhangrui/frontend-slides, MIT): «обзор» — все слайды лентой по ширине окна,
# «показ» (P) — один слайд, вписанный в окно целиком, как в PowerPoint. Листание: ← → пробел PageUp/PageDown
# Home/End, клик по правой/левой части, свайп, колесо; #N в адресе — ссылка на слайд; F — на весь экран; Esc — выход;
# N — заметки спикера под слайдом (слайд уменьшается и не закрывается панелью).
# Печать — слайд на страницу. Слайды не перекомпонуются под окно: масштабируется холст целиком.
_VIEWER_CSS = (
    ".deck{display:flex;flex-direction:column;align-items:center;gap:28px;padding:28px 0 64px}"
    ".slide{position:relative;flex:none;width:%W%px;height:%H%px;overflow:hidden;box-shadow:0 6px 30px #0008;"
    "transform-origin:top center}"
    "body.present{overflow:hidden;background:#000}"
    "body.present .deck{position:fixed;inset:0;display:block;padding:0}"
    "body.present .slide{position:absolute;left:50%;top:50%;margin:0!important;box-shadow:none;transform-origin:center;"
    "visibility:hidden}"
    "body.present .slide.on{visibility:visible}"
    "body.present.idle{cursor:none}"
    ".hud{position:fixed;right:14px;bottom:12px;z-index:3;display:flex;gap:10px;align-items:center;color:#b4b8bf;"
    "font-size:13px;font-variant-numeric:tabular-nums;transition:opacity .3s ease-out}"
    "body.present.idle .hud{opacity:0}"
    ".hud button{font:inherit;color:#e6e8eb;background:#ffffff14;border:1px solid #ffffff30;border-radius:6px;"
    "padding:3px 10px;cursor:pointer}"
    ".hud button:hover{background:#ffffff26}.hud button:focus-visible{outline:2px solid #fff;outline-offset:2px}"
    ".bar{position:fixed;left:0;bottom:0;z-index:3;height:3px;width:0;background:#ffffffa0;transition:width .25s ease-out}"
    "body:not(.present) .bar{display:none}"
    ".notes{display:none;position:fixed;left:0;right:0;bottom:0;z-index:2;height:28vh;overflow:auto;box-sizing:border-box;"
    "padding:16px max(20px,calc(50vw - 420px)) 44px;background:#15171b;border-top:1px solid #ffffff1f;color:#e6e8eb;"
    "font-size:17px;line-height:1.55;white-space:pre-wrap}"
    "body.notes-on .notes{display:block}.notes:empty::before{content:'—';color:#8a8f98}"
    "body.present.idle.notes-on{cursor:auto}body.notes-on .hud{opacity:1}"
    "@media (prefers-reduced-motion:reduce){.bar,.hud{transition:none}}"
    "@media print{@page{size:%W%px %H%px;margin:0}html,body{background:none}.hud,.bar,.notes{display:none!important}"
    ".deck{display:block!important;position:static!important;padding:0}"
    ".slide{position:relative!important;left:auto!important;top:auto!important;transform:none!important;"
    "margin:0!important;box-shadow:none;visibility:visible!important;break-after:page}}"
)

_VIEWER_JS = (
    "const S=[...document.querySelectorAll('.slide')],W=%W%,H=%H%,B=document.body,"
    "num=document.getElementById('num'),bar=document.getElementById('bar'),mode=document.getElementById('mode'),"
    "nbox=document.getElementById('notes'),nbtn=document.getElementById('notesbtn'),"
    "calm=matchMedia('(prefers-reduced-motion: reduce)').matches;let k=0,idle=0,wheel=0,tx=null;"
    "const on=()=>B.classList.contains('present'),non=()=>B.classList.contains('notes-on');"
    "function fit(){if(on()){const a=non()?innerHeight-nbox.offsetHeight:innerHeight,z=Math.min(innerWidth/W,a/H);"
    "S.forEach(s=>{s.style.top=`${a/2}px`;s.style.transform=`translate(-50%,-50%) scale(${z})`;s.style.marginBottom=''})}"
    "else{const z=Math.min(1,(innerWidth-40)/W);S.forEach(s=>{s.style.top='';s.style.transform=`scale(${z})`;"
    "s.style.marginBottom=`${(z-1)*H}px`})}}"
    "function show(){num.textContent=(k+1)+' / '+S.length;bar.style.width=(S.length>1?k/(S.length-1)*100:100)+'%';"
    "nbox.textContent=NOTES[k]||'';try{history.replaceState(null,'','#'+(k+1))}catch(e){}}"
    "function notes(v){B.classList.toggle('notes-on',v);nbtn.setAttribute('aria-pressed',v);fit();show()}"
    "function go(n,scroll=true){k=Math.max(0,Math.min(S.length-1,n));"
    "if(on())S.forEach((s,i)=>s.classList.toggle('on',i===k));"
    "else if(scroll)S[k].scrollIntoView({behavior:calm?'auto':'smooth',block:'center'});show()}"
    "function present(v){B.classList.toggle('present',v);if(!v)B.classList.remove('idle');mode.textContent=v?'Обзор (Esc)':'Показ (P)';fit();go(k)}"
    "function full(){const d=document;d.fullscreenElement?d.exitFullscreen():d.documentElement.requestFullscreen&&"
    "d.documentElement.requestFullscreen()}"
    "addEventListener('keydown',e=>{if(e.altKey||e.ctrlKey||e.metaKey)return;const K=e.key,P=on();"
    "if(K==='ArrowRight'||K==='PageDown'||K===' '||(P&&K==='ArrowDown')){e.preventDefault();go(k+1)}"
    "else if(K==='ArrowLeft'||K==='PageUp'||(P&&K==='ArrowUp')){e.preventDefault();go(k-1)}"
    "else if(K==='Home'){e.preventDefault();go(0)}else if(K==='End'){e.preventDefault();go(S.length-1)}"
    "else if(e.code==='KeyP')present(!P);else if(K==='Escape'&&P)present(false);else if(e.code==='KeyF')full();"
    "else if(e.code==='KeyN')notes(!non())});"
    "mode.addEventListener('click',e=>{e.stopPropagation();present(!on());mode.blur()});"
    "nbtn.addEventListener('click',e=>{e.stopPropagation();notes(!non());nbtn.blur()});"
    "nbox.addEventListener('click',e=>e.stopPropagation());"
    "document.querySelector('.deck').addEventListener('click',e=>{if(on())go(k+(e.clientX>innerWidth/3?1:-1))});"
    "addEventListener('wheel',e=>{if(!on()||Math.abs(e.deltaY)<8)return;const t=Date.now();"
    "if(t-wheel>450){wheel=t;go(k+(e.deltaY>0?1:-1))}},{passive:true});"
    "addEventListener('touchstart',e=>{tx=e.touches[0].clientX},{passive:true});"
    "addEventListener('touchend',e=>{if(tx===null||!on())return;const d=e.changedTouches[0].clientX-tx;tx=null;"
    "if(Math.abs(d)>50)go(k+(d<0?1:-1))});"
    "addEventListener('mousemove',()=>{B.classList.remove('idle');clearTimeout(idle);"
    "idle=setTimeout(()=>on()&&B.classList.add('idle'),2000)});"
    "const io=new IntersectionObserver(es=>{if(on())return;for(const x of es)if(x.isIntersecting){"
    "k=S.indexOf(x.target);show()}},{threshold:0.6});S.forEach(s=>io.observe(s));"
    "addEventListener('resize',fit);addEventListener('hashchange',()=>{const n=parseInt(location.hash.slice(1),10);"
    "if(n>0&&n-1!==k)go(n-1)});"
    "const h=parseInt(location.hash.slice(1),10);k=h>0?h-1:0;"
    "if(/[?&]present(=|&|$)/.test(location.search))present(true);else{fit();go(k,h>0)}"
)


def _font_faces(design: DesignSystem) -> str:
    """Встраиваются только OFL-гарнитуры из assets/fonts: системные Arial/Calibri распространять в файле нельзя,
    и они раздувают HTML на мегабайты — для них работает локальный шрифт зрителя."""
    css = []
    for key, path in design.font_files.items():
        fam, _, w = key.partition("|")
        if not Path(path).resolve().is_relative_to(ASSET_FONTS.resolve()):
            continue
        try:
            data = base64.b64encode(Path(path).read_bytes()).decode()
        except OSError:
            continue
        css.append(f"@font-face{{font-family:'{fam}';src:url(data:font/ttf;base64,{data});font-weight:{700 if w == 'b' else 400};font-style:normal}}")
    return "".join(css)


def _bg_css(bg, imgs: _Img) -> str:
    if bg.kind == "img" and bg.image_part and imgs.uri(bg.image_part):
        return f"background:url({imgs.uri(bg.image_part)}) center/cover"
    if bg.kind == "grad" and len(bg.grad) >= 2:
        return f"background:linear-gradient(135deg,{','.join('#' + c for c in bg.grad)})"
    return f"background:#{bg.color or 'FFFFFF'}"


def _shape(s: RShape, px_in: float, W: int, H: int, imgs: _Img, chart: ChartSpec | None, fg: str = "#888",
           chart_pt: float | None = None) -> str:
    if s.kind == "grp" or not s.box.visible():
        return ""
    b = s.box
    pos = f"left:{b.x * W:.1f}px;top:{b.y * H:.1f}px;width:{b.w * W:.1f}px;height:{b.h * H:.1f}px;"
    if s.rot:
        pos += f"transform:rotate({s.rot:.1f}deg);"
    if s.kind == "pic" or (s.kind == "sp" and s.fill_kind == "img" and s.image_part and not s.text):
        uri = imgs.uri(s.image_part) if s.image_part else None
        if not uri:
            return ""
        l, t, r, bt = s.crop
        vw, vh = max(1e-3, 1 - l - r), max(1e-3, 1 - t - bt)
        bw, bh = b.w * W / vw, b.h * H / vh
        radius = "border-radius:50%;" if s.geometry == "ellipse" else ""
        return (f"<div class='el' style='{pos}{radius}background:url({uri}) no-repeat;"
                f"background-size:{bw:.1f}px {bh:.1f}px;background-position:{-l * bw:.1f}px {-t * bh:.1f}px'></div>")
    if s.kind == "frame" and s.table:
        font = s.table_font
        style = f"font-size:{(font.size if font else 12) * px_in / 72:.1f}px;color:#{(font.color if font else None) or '222222'}"
        cells = s.table_cells or []

        def td(ri: int, ci: int, text: str) -> str:
            color, fill, bold = cells[ri][ci] if ri < len(cells) and ci < len(cells[ri]) else (None, None, ri == 0)
            css = (f"color:#{color};" if color else "") + (f"background:#{fill};" if fill else "")
            if re.fullmatch(r"[\d\s  .,%₽$€+\-−]+", text.strip() or "x"):
                css += "white-space:nowrap;"          # «2 060» не рвётся в столбик: числу браузер отдаёт ширину
            body = f"<b>{html.escape(text)}</b>" if bold else html.escape(text)
            return f"<td style='{css}'>{body}</td>" if css else f"<td>{body}</td>"
        rows = "".join("<tr>" + "".join(td(ri, ci, c) for ci, c in enumerate(r)) + "</tr>" for ri, r in enumerate(s.table))
        return f"<div class='el' style='{pos}{style}'><table class='t'>{rows}</table></div>"
    if s.kind == "frame" and chart is not None:
        return f"<div class='el' style='{pos}'>{_scaled_svg(chart, int(b.w * W), int(b.h * H), fg, chart_pt, px_in)}</div>"
    if s.kind not in ("sp", "cxn"):
        return ""
    css = pos
    if s.fill_kind == "solid" and s.fill:
        css += f"background:#{s.fill};"
    elif s.fill_kind == "grad" and len(s.grad) >= 2:
        css += f"background:linear-gradient(135deg,{','.join('#' + c for c in s.grad)});"
    if s.line:
        css += f"border:1px solid #{s.line};"
    if s.geometry == "ellipse":
        css += "border-radius:50%;"
    elif s.geometry in ("roundRect", "round2SameRect", "snipRoundRect"):
        css += f"border-radius:{min(b.w * W, b.h * H) * 0.1:.0f}px;"
    if s.kind == "cxn":
        return f"<div class='el' style='{pos}border-top:1px solid #{s.line or '888888'};height:0'></div>"
    if not s.text.strip():
        return f"<div class='el' style='{css}'></div>" if ("background" in css or "border" in css) else ""
    l, t, r, bt = s.insets
    css += f"padding:{t * H:.1f}px {r * W:.1f}px {bt * H:.1f}px {l * W:.1f}px;"
    css += {"ctr": "justify-content:center;", "b": "justify-content:flex-end;"}.get(s.anchor, "justify-content:flex-start;")
    paras = []
    for p in s.paras:
        align = {"ctr": "center", "r": "right", "just": "justify"}.get(p.align, "left")
        spans = []
        for run in p.runs:
            if run.text == "\n":
                spans.append("<br>")
                continue
            spans.append(f"<span style='font-size:{run.size * px_in / 72:.1f}px;color:#{run.color or '000000'};"
                         f"font-weight:{700 if run.bold else 400};{'font-style:italic;' if run.italic else ''}"
                         f"{_family_css(run.family)}'>{html.escape(run.text)}</span>")
        lh = 1.2 * p.line_spacing
        first = next((r for r in p.runs if r.text.strip()), None)     # маркер — кеглем и цветом текста абзаца
        bullet = (f"<span style='font-size:{first.size * px_in / 72:.1f}px;color:#{first.color or '000000'}'>• </span>"
                  if p.bullet and first is not None else "")
        nowrap = "" if s.wrap else "white-space:pre;"          # bodyPr wrap="none": строка не переносится
        paras.append(f"<p style='text-align:{align};line-height:{lh:.2f};padding-left:{p.level * 18}px;{nowrap}'>"
                     f"{bullet}{''.join(spans)}</p>")
    return f"<div class='el tx' style='{css}'>{''.join(paras)}</div>"


def _family_css(family: str) -> str:
    # «inherit» внутри списка гарнитур делает всё объявление недействительным — нужен обычный запасной стек
    return f"font-family:\"{html.escape(family)}\",{FALLBACK}" if family else ""


def _clip(text: str, room: int) -> str:
    """Подпись в room знаков: по границе слова, с «…» — обрезанная подпись легенды не должна выглядеть целой."""
    if len(text) <= room:
        return text
    cut = text[: room - 1].rsplit(" ", 1)[0] if " " in text[: room - 1] else text[: room - 1]
    return cut.rstrip(" ,;:—-") + "…"


def _n(v: float) -> str:
    from ..analytics.recommend import fmt_num
    return fmt_num(v, 1)


def _ticks(vmax: float) -> list[float]:
    """4 «круглых» деления оси до максимума: 0, 50, 100… — а не 72, 144, 216."""
    if vmax <= 0:
        return [1.0]
    raw = vmax / 4
    e = 10 ** math.floor(math.log10(raw))
    step = next(k * e for k in (1, 2, 2.5, 5, 10) if k * e >= raw)
    return [step * k for k in range(1, int(math.ceil(vmax / step - 1e-9)) + 1)]


SVG_FS = 11                       # кегль подписей в _svg, px


def _scaled_svg(ch: ChartSpec, w: int, h: int, fg: str, size_pt: float | None, px_in: float) -> str:
    """График с кеглем, как в .pptx: раскладка на холсте меньше рамки и растяжение viewBox до рамки —
    шрифт, отступы и линии растут вместе, прореживание подписей учитывает меньший холст."""
    k = max(1.0, (size_pt or 12) * px_in / 72 / SVG_FS)
    iw, ih = max(40, int(w / k)), max(30, int(h / k))
    svg = _svg(ch, iw, ih, fg)
    head = f"<svg width='{iw}' height='{ih}'"
    if not svg.startswith(head):
        return svg
    return f"<svg viewBox='0 0 {iw} {ih}' width='{w}' height='{h}'" + svg[len(head):]


def _thin(n: int, room_px: float, label_px: float) -> int:
    """Шаг подписей категорий: подпись через одну/две, если иначе они налезают друг на друга."""
    return max(1, math.ceil(n * label_px / max(1.0, room_px)))


def _svg(ch: ChartSpec, w: int, h: int, fg: str = "#888") -> str:
    """SVG-версия нативного графика: для HTML-экспорта и превью вариантов в UI. Повторяет .pptx: полосы —
    горизонтально (первая категория снизу), подписи осей прорежены, подписи значений — если не частокол."""
    fs = SVG_FS
    esc = html.escape
    if ch.chart_type in ("pie", "doughnut"):
        vals = ch.series[0].values if ch.series else []
        total = sum(vals) or 1
        longest = max((len(str(c)) for c in ch.categories), default=0)
        leg_w = min(w * 0.5, longest * fs * 0.58 + 26)
        side = w - leg_w >= h * 0.85                          # рамка широкая — легенда справа от кольца
        room2 = max(6, int((w / 2 - 26) / (fs * 0.58)))       # знаков в колонке легенды из двух
        cols = 1 if side or longest > room2 else 2            # длинные подписи — в столбик, целиком
        room = int((leg_w - 26) / (fs * 0.58)) if side else room2 if cols == 2 else max(6, int((w - 26) / (fs * 0.58)))
        rows = math.ceil(len(ch.categories) / cols)
        leg_h = 0 if side else 16 * rows + 4
        if side:
            cx, cy, r = (w - leg_w) / 2, h / 2, max(10.0, min(w - leg_w, h) / 2 - 6)
            lx, ly = w - leg_w + 4, h / 2 - 16 * rows / 2 + 12
        else:
            cx, cy, r = w / 2, (h - leg_h) / 2, max(10.0, min(w, h - leg_h) / 2 - 6)
            lx, ly = 8, h - leg_h + 14
        a0, out = -math.pi / 2, []
        colors = (ch.point_colors or [ch.series[0].color or "0077FF"]) if ch.series else ["0077FF"]
        for i, v in enumerate(vals):
            a1 = a0 + 2 * math.pi * v / total
            large = 1 if a1 - a0 > math.pi else 0
            color = colors[i % len(colors)]
            out.append(f"<path d='M{cx:.1f},{cy:.1f} L{cx + r * math.cos(a0):.1f},{cy + r * math.sin(a0):.1f} "
                       f"A{r:.1f},{r:.1f} 0 {large} 1 {cx + r * math.cos(a1):.1f},{cy + r * math.sin(a1):.1f} Z' "
                       f"fill='#{color}'/>")
            mid = (a0 + a1) / 2
            if v / total >= 0.06:
                rr = r * (0.78 if ch.chart_type == "doughnut" else 0.62)
                pct = v if ch.number_format.endswith('"%"') else v / total * 100
                out.append(f"<text x='{cx + rr * math.cos(mid):.1f}' y='{cy + rr * math.sin(mid) + 4:.1f}' "
                           f"text-anchor='middle' fill='#fff' font-weight='600'>{_n(pct)}%</text>")
            a0 = a1
        legend = "".join(
            f"<text x='{lx + (i % cols) * (w / 2):.0f}' y='{ly + 16 * (i // cols):.0f}' fill='{fg}'>"
            f"<tspan fill='#{colors[i % len(colors)]}'>■</tspan> {esc(_clip(str(c), room))}</text>"
            for i, c in enumerate(ch.categories))
        mask = (f"<mask id='m{id(ch)}'><rect width='{w}' height='{h}' fill='white'/><circle cx='{cx:.1f}' cy='{cy:.1f}' "
                f"r='{r * 0.55:.1f}' fill='black'/></mask>") if ch.chart_type == "doughnut" else ""
        group = f"<g mask='url(#m{id(ch)})'>" if mask else "<g>"
        return f"<svg width='{w}' height='{h}' font-size='{fs}'>{mask}{group}{''.join(out)}</g>{legend}</svg>"
    pad_l, pad_b, pad_t = 44, 36, 16
    if ch.chart_type == "scatter":
        return _svg_scatter(ch, w, h, fg, pad_l, pad_b, pad_t)
    if ch.chart_type in ("bar", "bar_stacked"):
        return _svg_hbar(ch, w, h, fg)
    stacked = ch.chart_type == "column_stacked"
    if stacked:
        vmax = max((sum(s.values[i] for s in ch.series if i < len(s.values)) for i in range(len(ch.categories))),
                   default=1) or 1
    else:
        vmax = max((v for s in ch.series for v in s.values), default=1) or 1
    ticks = _ticks(vmax)
    vmax = ticks[-1]
    legend = ch.legend and len(ch.series) > 1
    pad_b += 16 if legend else 0
    n, m = max(1, len(ch.categories)), max(1, len(ch.series))
    gw = (w - pad_l - 10) / n
    ih = h - pad_b - pad_t
    base = h - pad_b
    out = [f"<svg width='{w}' height='{h}' font-size='{fs}' fill='{fg}'>",
           f"<line x1='{pad_l}' y1='{base}' x2='{w - 10}' y2='{base}' stroke='{fg}' stroke-opacity='.6'/>"]
    for tv in ticks:
        y = base - ih * tv / vmax
        out.append(f"<line x1='{pad_l}' y1='{y:.1f}' x2='{w - 10}' y2='{y:.1f}' stroke='{fg}' stroke-opacity='.18'/>"
                   f"<text x='{pad_l - 6}' y='{y + 4:.1f}' text-anchor='end'>{_n(tv)}</text>")
    labels_ok = ch.data_labels and n * m <= 24
    for si, s in enumerate(ch.series):
        color = "#" + (s.color or "0077FF")
        if ch.chart_type in ("line", "area"):
            pts = [(pad_l + gw * (i + 0.5), base - v / vmax * ih) for i, v in enumerate(s.values)]
            if ch.chart_type == "area" and pts:
                out.append(f"<polygon points='{pts[0][0]:.1f},{base} {' '.join(f'{x:.1f},{y:.1f}' for x, y in pts)} "
                           f"{pts[-1][0]:.1f},{base}' fill='{color}' fill-opacity='.18'/>")
            out.append(f"<polyline points='{' '.join(f'{x:.1f},{y:.1f}' for x, y in pts)}' fill='none' stroke='{color}' "
                       f"stroke-width='2.5' stroke-linejoin='round'/>")
            if labels_ok and len(pts) <= 12:
                show = set(range(len(pts)))
            elif pts:                            # длинный ряд: подписаны начало, конец и пик
                show = {0, len(pts) - 1, max(range(len(s.values)), key=lambda i: s.values[i])}
            else:
                show = set()
            for i, ((x, y), v) in enumerate(zip(pts, s.values)):
                out.append(f"<circle cx='{x:.1f}' cy='{y:.1f}' r='{3.2 if len(pts) <= 24 else 2}' fill='{color}'/>")
                if i in show:
                    out.append(f"<text x='{x:.1f}' y='{y - 8:.1f}' text-anchor='middle' font-weight='600'>{_n(v)}</text>")
        elif stacked:                            # слои друг на друге: снизу — первая серия
            bw = gw * 0.62
            for i, v in enumerate(s.values):
                below = sum(x.values[i] for x in ch.series[:si] if i < len(x.values))
                y0 = base - (below + v) / vmax * ih
                x = pad_l + gw * i + gw * 0.19
                out.append(f"<rect x='{x:.1f}' y='{y0:.1f}' width='{bw:.1f}' height='{v / vmax * ih:.1f}' fill='{color}'/>")
                if v / vmax * ih > 14 and bw > 26:
                    out.append(f"<text x='{x + bw / 2:.1f}' y='{y0 + v / vmax * ih / 2 + 4:.1f}' text-anchor='middle' "
                               f"fill='#fff'>{_n(v)}</text>")
        else:
            hist = ch.chart_type == "histogram"   # корзины вплотную
            bw = gw * (0.94 if hist else 0.7) / m
            for i, v in enumerate(s.values):
                bh = v / vmax * ih
                x = pad_l + gw * i + gw * (0.03 if hist else 0.15) + bw * si
                fill = "#" + ch.point_colors[i % len(ch.point_colors)] if ch.point_colors and m == 1 else color
                out.append(f"<rect x='{x:.1f}' y='{base - bh:.1f}' width='{bw:.1f}' height='{bh:.1f}' fill='{fill}'/>")
                if labels_ok and bw >= 14:
                    out.append(f"<text x='{x + bw / 2:.1f}' y='{base - bh - 4:.1f}' text-anchor='middle'>{_n(v)}</text>")
    longest = max((len(str(c)) for c in ch.categories), default=1)
    lab_px = min(18, longest) * fs * 0.58 + 8
    step = _thin(n, w - pad_l - 10, lab_px)
    for i, c in enumerate(ch.categories):
        last = i == n - 1
        if (i % step and not last) or (not last and step > 1 and n - 1 - i < step):
            continue                             # подпись вплотную к последней — пропускаем, последняя важнее
        x = pad_l + gw * (i + 0.5)
        label = esc(str(c))[:18]
        if last and x + len(label) * fs * 0.29 > w - 2:   # последняя у края — прижата вправо, не обрезана
            out.append(f"<text x='{w - 2:.1f}' y='{base + 15}' text-anchor='end'>{label}</text>")
            continue
        out.append(f"<text x='{x:.1f}' y='{base + 15}' text-anchor='middle'>{label}</text>")
    if legend:                                   # легенда в одну строку: ширина поровну на серию, подпись по слову
        x, slot = 8, (w - 8) / len(ch.series)
        room = max(4, int((slot - 22) / (fs * 0.58)))
        for s in ch.series:
            name = esc(_clip(s.name, room))
            out.append(f"<text x='{x:.0f}' y='{h - 6}'><tspan fill='#{s.color or '0077FF'}'>■</tspan> {name}</text>")
            x += slot
    out.append("</svg>")
    return "".join(out)


def _svg_hbar(ch: ChartSpec, w: int, h: int, fg: str) -> str:
    """Горизонтальные полосы: как в PowerPoint — первая категория внизу, подписи категорий слева."""
    fs = 11
    cats = list(ch.categories)
    n = max(1, len(cats))
    stacked = ch.chart_type == "bar_stacked"
    if stacked:
        totals = [sum(s.values[i] for s in ch.series if i < len(s.values)) for i in range(n)]
    else:
        totals = [max((s.values[i] for s in ch.series if i < len(s.values)), default=0) for i in range(n)]
    vmax = max(totals, default=1) or 1
    longest = max((len(str(c)) for c in cats), default=4)
    pad_l = int(min(w * 0.38, max(40, min(26, longest) * fs * 0.58 + 10)))
    pad_r, pad_t, pad_b = 46, 6, 8
    gh = (h - pad_t - pad_b) / n
    iw = w - pad_l - pad_r
    m = 1 if stacked else max(1, len(ch.series))
    bh = gh * 0.66 / m
    out = [f"<svg width='{w}' height='{h}' font-size='{fs}' fill='{fg}'>",
           f"<line x1='{pad_l}' y1='{pad_t}' x2='{pad_l}' y2='{h - pad_b}' stroke='{fg}' stroke-opacity='.6'/>"]
    for i, c in enumerate(cats):
        y = pad_t + gh * (n - 1 - i)              # первая категория — нижняя строка
        out.append(f"<text x='{pad_l - 6}' y='{y + gh / 2 + 4:.1f}' text-anchor='end'>{html.escape(str(c))[:26]}</text>")
        left = 0.0
        for si, s in enumerate(ch.series):
            v = s.values[i] if i < len(s.values) else 0
            bw = v / vmax * iw
            x = pad_l + (left / vmax * iw if stacked else 0)
            yy = y + gh * 0.17 + (0 if stacked else bh * si)
            fill = ch.point_colors[i % len(ch.point_colors)] if ch.point_colors else (s.color or "0077FF")
            out.append(f"<rect x='{x:.1f}' y='{yy:.1f}' width='{max(0.0, bw):.1f}' height='{bh:.1f}' fill='#{fill}'/>")
            if ch.data_labels and not stacked and bh >= 9:
                out.append(f"<text x='{x + bw + 4:.1f}' y='{yy + bh / 2 + 4:.1f}'>{_n(v)}</text>")
            left += v
    out.append("</svg>")
    return "".join(out)


def _svg_scatter(ch: ChartSpec, w: int, h: int, fg: str, pad_l: int, pad_b: int, pad_t: int) -> str:
    ys = ch.series[0].values if ch.series else []
    xs = ch.x_values[: len(ys)]
    if not xs:
        return f"<svg width='{w}' height='{h}'></svg>"
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    dx, dy = (x1 - x0) or 1, (y1 - y0) or 1
    iw, ih = w - pad_l - 14, h - pad_b - pad_t
    color = "#" + ((ch.series[0].color if ch.series else None) or "0077FF")
    out = [f"<svg width='{w}' height='{h}' font-size='11' fill='{fg}'>",
           f"<line x1='{pad_l}' y1='{h - pad_b}' x2='{w - 10}' y2='{h - pad_b}' stroke='{fg}'/>",
           f"<line x1='{pad_l}' y1='{pad_t}' x2='{pad_l}' y2='{h - pad_b}' stroke='{fg}'/>"]
    for k in range(5):
        gx, gy = x0 + dx * k / 4, y0 + dy * k / 4
        out.append(f"<text x='{pad_l + iw * k / 4:.1f}' y='{h - pad_b + 15}' text-anchor='middle'>{gx:g}</text>"
                   f"<text x='{pad_l - 6}' y='{h - pad_b - ih * k / 4 + 4:.1f}' text-anchor='end'>{gy:g}</text>")
    out += [f"<circle cx='{pad_l + (x - x0) / dx * iw:.1f}' cy='{h - pad_b - (y - y0) / dy * ih:.1f}' r='4' "
            f"fill='{color}' fill-opacity='.75'/>" for x, y in zip(xs, ys)]
    if ch.x_title:
        out.append(f"<text x='{pad_l + iw / 2:.1f}' y='{h - 4}' text-anchor='middle'>{html.escape(ch.x_title)}</text>")
    out.append("</svg>")
    return "".join(out)
