import { useMemo, useState } from "react";
import { api, Finding, RunView, VizWhy, waitJob } from "./api";

const SEV = { error: "ошибка", warning: "предупр.", info: "инфо" } as const;
const CAT: Record<string, string> = {
  layout: "Вёрстка", template: "Шаблон", density: "Плотность", integrity: "Целостность", content: "Содержание",
};

export function Results({ run, onUpdate }: { run: RunView; onUpdate: (r: RunView) => void }) {
  const names = Object.keys(run.variants);
  const [variant, setVariant] = useState(names[0]);
  const [slide, setSlide] = useState(0);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [fixing, setFixing] = useState("");
  const v = run.variants[variant];
  const findings = v.audit.findings;
  const onSlide = useMemo(() => findings.filter((f) => f.slide_index === slide), [findings, slide]);
  const cnt = (sev: Finding["severity"], list = findings) => list.filter((f) => f.severity === sev).length;

  const toggle = (id: string) =>
    setSelected((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  const applyFixes = async () => {
    setFixing("Исправление…");
    try {
      const { job_id } = await api.fix(run.run_id, variant, Array.from(selected));
      await waitJob(job_id, (j) => setFixing(`${j.stage} ${j.elapsed}s`));
      onUpdate(await api.run(run.run_id));
      setSelected(new Set());
    } catch (e) {
      alert(String(e));
    }
    setFixing("");
  };

  const png = v.slides[slide]?.png;
  const [stamp, setStamp] = useState(0);          // после пересборки — свежий HTML во фрейме
  const htmlFile = v.files.html;

  const reviseViz = async (choice: { chart?: number; title?: number }) => {
    const { job_id } = await api.viz(run.run_id, variant, slide, choice);
    await waitJob(job_id, () => undefined);
    onUpdate(await api.run(run.run_id));
    setStamp(Date.now());
  };

  return (
    <section className="card">
      <h2>
        5. Результат: «{run.title}» <small className="muted">за {run.timings.total?.toFixed(0)} с · режим {run.mode}</small>
      </h2>
      {run.brand && (
        <p className="brandline">
          Брендбук «{run.brand.name}»:{" "}
          {run.brand.applied ? (
            <>
              {Object.keys(run.brand.color_map).length} цветов шаблона →{" "}
              {Array.from(new Set(Object.values(run.brand.color_map))).map((h) => (
                <span key={h} className="dotc" style={{ background: `#${h}` }} title={`#${h}`} />
              ))}{" "}
              · шрифты {Array.from(new Set(Object.values(run.brand.fonts))).join(", ") || "—"} · логотипов заменено {run.brand.logos}
            </>
          ) : (
            "приоритет у шаблона — разобран, но не применён"
          )}
        </p>
      )}
      {run.notes.map((n) => (
        <p key={n} className="warnline">
          {n}
        </p>
      ))}

      <div className="variants">
        {names.map((n) => {
          const x = run.variants[n];
          return (
            <button key={n} className={n === variant ? "variant active" : "variant"} onClick={() => { setVariant(n); setSlide(0); setSelected(new Set()); }}>
              <b>{x.label}</b>
              <small>
                {x.slides.length} слайдов · {cnt("error", x.audit.findings)} ош. · {cnt("warning", x.audit.findings)} пред. · {x.timings.total?.toFixed(0)} с
              </small>
              <span className="thumbs">
                {x.slides.slice(0, 6).map((s) => (s.png ? <img key={s.index} src={api.file(run.run_id, s.png)} loading="lazy" /> : null))}
              </span>
            </button>
          );
        })}
      </div>

      <div className="downloads">
        {Object.entries(v.files).map(([k, p]) => (
          <a key={k} className="btn" href={api.file(run.run_id, p)} target={k === "html" ? "_blank" : undefined} download={k !== "html"}>
            ⬇ {k.toUpperCase()}
          </a>
        ))}
        <span className="muted small">
          Аудит: детерминированных {findings.filter((f) => f.deterministic).length} · контекстуальных (VLM) {findings.filter((f) => !f.deterministic).length} ·
          исправлено автоматически {v.audit.fixed.length} · VLM: {v.audit.semantic_status}
        </span>
      </div>

      <div className="audit">
        <div className="strip">
          {v.slides.map((s, i) => {
            const f = findings.filter((x) => x.slide_index === i);
            return (
              <button key={i} className={i === slide ? "sthumb active" : "sthumb"} onClick={() => setSlide(i)} title={s.title}>
                {s.png ? <img src={api.file(run.run_id, s.png)} loading="lazy" /> : <span>{i + 1}</span>}
                {cnt("error", f) > 0 && <em className="badge err">{cnt("error", f)}</em>}
                {cnt("error", f) === 0 && cnt("warning", f) > 0 && <em className="badge warn">{cnt("warning", f)}</em>}
              </button>
            );
          })}
        </div>
        <div className="viewer">
          <div className="stage">
            {png ? (
              <img src={api.file(run.run_id, png)} />
            ) : htmlFile ? (
              <iframe
                className="slideframe"
                title={`Слайд ${slide + 1}`}
                src={`${api.file(run.run_id, htmlFile)}?present&t=${stamp}#${slide + 1}`}
              />
            ) : (
              <div className="nopng">нет рендера (LibreOffice не найден)</div>
            )}
            {onSlide
              .filter((f) => f.box)
              .map((f) => (
                <div key={f.id} className={`box ${f.severity} ${selected.has(f.id) ? "sel" : ""}`} title={f.message}
                  style={{ left: `${f.box!.x * 100}%`, top: `${f.box!.y * 100}%`, width: `${f.box!.w * 100}%`, height: `${f.box!.h * 100}%` }} />
              ))}
          </div>
          <p className="muted small">
            Слайд {slide + 1} / {v.slides.length}: {v.slides[slide]?.title} · образец шаблона №{v.slides[slide]?.template_slide} · {v.slides[slide]?.kind}
          </p>
        </div>
        <div className="findings">
          <h3>Замечания слайда ({onSlide.length})</h3>
          {onSlide.length === 0 && <p className="muted">Нет замечаний</p>}
          {onSlide.map((f) => (
            <label key={f.id} className={`finding ${f.severity}`}>
              <input type="checkbox" disabled={!f.fix_id} checked={selected.has(f.id)} onChange={() => toggle(f.id)} />
              <span>
                <b>{CAT[f.category] ?? f.category}</b> · {SEV[f.severity]} {f.deterministic ? "" : "· 🤖 VLM"}
                <br />
                {f.message}
                <br />
                <code>{f.check_id}</code> {f.fix_id ? <em>исправление: {f.fix_id}</em> : <em>только показать</em>}
              </span>
            </label>
          ))}
          {v.slides[slide]?.viz && (
            <Why key={`${variant}-${slide}`} viz={v.slides[slide].viz!} onApply={reviseViz} />
          )}
          <div className="fixbar">
            <button className="link" onClick={() => setSelected(new Set(findings.filter((f) => f.fix_id).map((f) => f.id)))}>
              выбрать все исправимые ({findings.filter((f) => f.fix_id).length})
            </button>
            <button className="primary" disabled={!selected.size || !!fixing} onClick={applyFixes}>
              {fixing || `Исправить выбранное (${selected.size})`}
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}


/** Слайд с данными: 2–3 готовых графика с превью и 2–3 вывода — выбор пользователя пересобирает слайд.
 *  Ниже — почему рейтинг такой: задача по профилю и цели, причины из свойств данных. */
function Why({ viz, onApply }: { viz: VizWhy; onApply: (c: { chart?: number; title?: number }) => Promise<void> }) {
  const [chart, setChart] = useState(viz.chosen);
  const [title, setTitle] = useState(Math.max(0, viz.titles.indexOf(viz.current_title)));
  const [busy, setBusy] = useState(false);
  const curTitle = Math.max(0, viz.titles.indexOf(viz.current_title));
  const changed = chart !== viz.chosen || title !== curTitle;

  const apply = async () => {
    setBusy(true);
    try {
      await onApply({ chart: chart !== viz.chosen ? chart : undefined, title: title !== curTitle ? title : undefined });
    } catch (e) {
      alert(String(e));
    }
    setBusy(false);
  };

  return (
    <div className="why">
      <h3>
        Варианты графика и вывода{" "}
        <span className={viz.insights_source === "llm" ? "src llm" : "src"}>
          {viz.insights_source === "llm" ? "выводы: модель + расчёт" : "выводы: расчёт по данным"}
        </span>
      </h3>
      <p className="small">
        Задача: <b>{viz.task}</b>
        {viz.task_reasons[0] ? ` — ${viz.task_reasons[0]}` : ""}
      </p>
      {viz.alternatives.length > 0 && (
        <div className="alts" role="radiogroup" aria-label="Вариант графика">
          {viz.alternatives.map((a, i) => (
            <button
              key={a.chart + i}
              type="button"
              role="radio"
              aria-checked={i === chart}
              className={i === chart ? "alt on" : "alt"}
              onClick={() => setChart(i)}
              title={a.reasons.join("; ")}
            >
              <span className="pv" dangerouslySetInnerHTML={{ __html: a.preview }} />
              <span className="alabel">
                <b>{i + 1}. {a.label}</b> <span className="score">{a.score}</span>
                {i === viz.chosen && <span className="pick">на слайде</span>}
              </span>
              <span className="small">{a.reasons.join("; ")}</span>
            </button>
          ))}
        </div>
      )}
      {viz.alternatives.length === 0 && viz.options.length > 0 && (
        <ol>
          {viz.options.map((o, i) => (
            <li key={o.chart + i} className={i === 0 ? "chosen" : ""}>
              <b>{o.chart}</b> <span className="score">{o.score}</span>
              {i === 0 && <span className="pick">на слайде</span>}
              <br />
              <span className="small">{o.reasons.join("; ")}</span>
            </li>
          ))}
        </ol>
      )}
      {viz.titles.length > 1 && (
        <fieldset className="titles">
          <legend className="small">Вывод в заголовке</legend>
          {viz.titles.map((t, i) => (
            <label key={i} className={i === title ? "tchoice on" : "tchoice"}>
              <input type="radio" name="title" checked={i === title} onChange={() => setTitle(i)} />
              <span>
                {t}
                {i === curTitle && <span className="pick">сейчас</span>}
              </span>
            </label>
          ))}
        </fieldset>
      )}
      <button className="primary" disabled={!changed || busy} onClick={apply}>
        {busy ? "Пересборка…" : "Пересобрать слайд"}
      </button>
      {viz.source && <p className="muted small">{viz.source}</p>}
    </div>
  );
}
