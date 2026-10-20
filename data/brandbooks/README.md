# Примеры брендбуков (второй этап, п. 7)

Вымышленный бренд «ОблакоПро» в форматах, которые принимает сервис (`deckgen run … --brand <путь>` или загрузка в UI).
Пересоздаются командой `python scripts/make_brandbooks.py`.

| путь | формат | что из него берётся |
|---|---|---|
| `oblakopro/` | папка | всё ниже + логотипы `logos/logo_dark.png` (для светлого фона) и `logo_light.png` (для тёмного) |
| `oblakopro/tokens.json` | W3C Design Tokens (`$value`, `$type`) | палитра с ролями, шрифты заголовков и текста, отступы |
| `oblakopro_figma_tokens.json` | экспорт из Figma (Tokens Studio: `value`, `type: color / fontFamilies`) | то же |
| `oblakopro_guideline.pdf` | PDF-гайдлайн | HEX/RGB с подписями → роли цветов, «Заголовки — …» → шрифты, правила использования |

Палитра: основной фиолетовый #5B3DF5, оранжевый #FF7A1A, зелёный #13B57D, жёлтый #FFC145, текст #1E1B2E.
Шрифт: Golos Text. При конфликте с шаблоном побеждает брендбук (`config.yaml: brand.priority`).
