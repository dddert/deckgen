import { useEffect, useState } from "react";
import { api, BrandExample, BrandView } from "./api";

const ROLE_RU: Record<string, string> = {
  primary: "основной", accent: "акцент", text: "текст", background: "фон", neutral: "нейтральный", surface: "подложка",
};

type Props = {
  value: BrandView | null;
  onChange: (b: BrandView | null) => void;
  priority: "brand" | "template";
  onPriority: (p: "brand" | "template") => void;
  onError: (e: string) => void;
};

/** Брендбук поверх шаблона: примеры или свои файлы (токены JSON, PDF-гайдлайн, логотипы, примеры слайдов .pptx). */
export function BrandPicker({ value, onChange, priority, onPriority, onError }: Props) {
  const [examples, setExamples] = useState<BrandExample[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.brands().then(setExamples).catch(() => undefined);
  }, []);

  const pickExample = async (id: string) => {
    setBusy(true);
    try {
      onChange(await api.brand(id));
    } catch (e) {
      onError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const upload = async (files: File[]) => {
    if (!files.length) return;
    setBusy(true);
    try {
      onChange(await api.uploadBrand(files));
    } catch (e) {
      onError(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="card">
      <h2>
        2. Брендбук <small className="muted">необязательно — без него стиль берётся из шаблона</small>
      </h2>
      <div className="templates">
        {examples.map((x) => (
          <button key={x.id} className={value?.id === x.id ? "tpl active" : "tpl"} onClick={() => pickExample(x.id)} disabled={busy}>
            <b>{x.name}</b>
            <small>пример · {x.kind}</small>
          </button>
        ))}
        <label className="tpl upload">
          <b>+ Загрузить брендбук</b>
          <small>токены .json, гайдлайн .pdf, логотипы .png, примеры .pptx</small>
          <input type="file" multiple hidden accept=".json,.pdf,.png,.jpg,.jpeg,.webp,.pptx,.svg"
            onChange={(e) => upload(Array.from(e.target.files ?? []))} />
        </label>
        {value && (
          <button className="link" onClick={() => onChange(null)}>
            убрать брендбук
          </button>
        )}
      </div>
      {busy && <p className="muted">Разбор брендбука…</p>}
      {value && (
        <div className="brandview">
          <div>
            <h3>Палитра</h3>
            <div className="brandcolors">
              {value.colors.map((c) => (
                <figure key={c.hex}>
                  <span style={{ background: `#${c.hex}` }} />
                  <figcaption>
                    <b>{ROLE_RU[c.role] ?? c.role}</b>
                    <code>#{c.hex}</code>
                  </figcaption>
                </figure>
              ))}
            </div>
            <p>
              Шрифты: <b>{value.heading_font ?? "—"}</b> (заголовки) · <b>{value.body_font ?? "—"}</b> (текст)
              {Object.keys(value.spacing).length > 0 && (
                <span className="muted small">
                  {" "}· сетка: {Object.entries(value.spacing).map(([k, v]) => `${k.split(".").pop()} ${v}`).join(", ")}
                </span>
              )}
            </p>
            <div className="priority">
              При конфликте с шаблоном побеждает:
              <label>
                <input type="radio" checked={priority === "brand"} onChange={() => onPriority("brand")} /> брендбук
              </label>
              <label>
                <input type="radio" checked={priority === "template"} onChange={() => onPriority("template")} /> шаблон
              </label>
            </div>
          </div>
          <div>
            <h3>Логотипы</h3>
            {value.logos.length === 0 && <p className="muted small">нет — останется логотип шаблона</p>}
            <div className="brandlogos">
              {value.logos.map((l) => (
                <figure key={l.url} className={l.variant === "light" ? "on-dark" : "on-light"}>
                  <img src={l.url} alt={l.name} />
                  <figcaption>{l.variant === "light" ? "для тёмного фона" : l.variant === "dark" ? "для светлого фона" : l.name}</figcaption>
                </figure>
              ))}
            </div>
            {value.rules.length > 0 && (
              <>
                <h3>Правила из гайдлайна</h3>
                <ul className="rules">
                  {value.rules.map((r) => (
                    <li key={r}>{r}</li>
                  ))}
                </ul>
              </>
            )}
            <p className="muted small">Источники: {value.sources.join("; ")}</p>
            {value.notes.map((n) => (
              <p key={n} className="muted small">
                {n}
              </p>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
