# Как выложить «Цифровой дизайнер презентаций» на сервер вуза (КУБИТ)

Инструкция для того, кто видит проект впервые. Итог — работающее веб-приложение по адресу
**https://deckgen-fiudeus.kubit.internal**. Всё делается в браузере (GitLab) и одной командой `git push`.

Как это устроено: код лежит в GitLab вуза. При пуше в ветку `main` GitLab сам собирает Docker-образ (задание
`build`) и разворачивает его в кластере (задание `deploy`). Всё это уже описано в файлах проекта:
`.gitlab-ci.yml`, `Dockerfile`, `k8s/app.yaml` — их менять не нужно.

## Что лежит в архиве

| что | зачем |
|---|---|
| весь код и история git (`.git`) | можно сразу пушить |
| `.env` | ключ и адрес модели (Inference API организаторов) — **секрет** |
| `КУБИТ_переменные_CI.txt` | три значения из портала КУБИТ для GitLab — **секрет** |
| `DEPLOY_KUBIT.md` | эта инструкция |

Секретные файлы в git не коммитятся (они в `.gitignore`) — так и оставить.

## Что понадобится

- Вход в GitLab вуза: https://gitlab.kubit.internal, кнопка **KUBIT**.
- Доступ к проекту **deckgen** в GitLab, который Артём подключил в портале КУБИТ (раздел ML → «Приложения из
  GitLab» → приложение `deckgen`). Если проекта не видно — попросить Артёма добавить вас в проект с ролью
  **Maintainer** (Settings → Members). Без Maintainer нельзя заводить переменные CI.
- Git на компьютере. Python и Docker для выкладки **не нужны**.

## Шаг 1. Распаковать и проверить

```bash
cd deckgen
git status            # должна быть ветка final-improvements
git log --oneline -3  # последние коммиты — «Развёртывание в кластер КУБИТ…» и др.
```

## Шаг 2. Привязать к проекту в GitLab

Открыть проект deckgen в GitLab → кнопка **Code** → скопировать адрес «Clone with HTTPS», например
`https://gitlab.kubit.internal/<группа>/deckgen.git`.

```bash
git remote remove origin                      # старый адрес из архива
git remote add origin https://gitlab.kubit.internal/<группа>/deckgen.git
```

Пока **не пушить** — сначала шаги 3–5, иначе первый запуск конвейера упадёт.

## Шаг 3. Переменные CI

GitLab → проект → **Settings → CI/CD → Variables → Add variable**. Для каждой строки: Key, Type, флаги, Value.
Флаг **Expand variable reference** снимать не нужно.

Из файла `КУБИТ_переменные_CI.txt`:

| Key | Type | Masked | Protected | Value |
|---|---|---|---|---|
| `KUBE_NAMESPACE` | Variable | — | — | `u-fiudeus` |
| `KUBE_TOKEN` | Variable | ✔ | ✔ | длинная строка `eyJhbGciOi…` целиком, одной строкой |
| `KUBE_CA` | **File** | — | — | весь блок от `-----BEGIN CERTIFICATE-----` до `-----END CERTIFICATE-----` |

Из файла `.env` (открыть любым редактором):

| Key | Type | Masked | Protected | Value |
|---|---|---|---|---|
| `LLM_BASE_URL` | Variable | — | — | значение `LLM_BASE_URL` (адрес с `/v1` на конце) |
| `LLM_SERVED_NAME` | Variable | — | — | значение `LLM_SERVED_NAME` (`qwen38-27b-fp8`) |
| `LLM_API_KEY` | Variable | ✔ | ✔ | значение `LLM_API_KEY` |
| `LLM_PROJECT_ID` | Variable | ✔ | ✔ | значение `LLM_PROJECT_ID` |

Если GitLab не даёт поставить **Masked** (ругается на символы) — сохранить без Masked, только Protected.

`APP_NAME`, `VLM_*` заводить не нужно: имя приложения по умолчанию `deckgen`, VLM берёт значения LLM.

## Шаг 4. Deploy token (кластер по нему скачивает образ)

GitLab → проект → **Settings → Repository → Deploy tokens → Add token**:

- Name: ровно `gitlab-deploy-token`
- Scopes: только **read_registry**
- Expiration — пусто или через год

Записывать сам токен никуда не нужно — GitLab подставит его в конвейер сам.

## Шаг 5. Защитить ветку main

GitLab → проект → **Settings → Repository → Protected branches**. Если `main` там нет — добавить: Branch `main`,
Allowed to merge / push — **Maintainers**.

Это обязательно: переменные с флагом Protected (`KUBE_TOKEN`, ключ модели) GitLab отдаёт только защищённым
веткам. Без этого задание `deploy` упадёт с ошибкой авторизации kubectl.

Если на `main` запрещён прямой пуш, а нужно запушить — временно разрешить Maintainers push (на этом же экране).

## Шаг 6. Запушить в main

```bash
git push origin final-improvements:main
```

Если GitLab отвечает, что `main` уже содержит другие коммиты (`rejected … fetch first`), — в проекте лежит
что-то своё. Посмотреть, что там; если это пустой README от создания проекта, можно перезаписать:

```bash
git push --force origin final-improvements:main
```

(для `--force` в Protected branches должна быть включена галочка **Allowed to force push**; после пуша её можно
снять).

## Шаг 7. Дождаться конвейера

GitLab → проект → **Build → Pipelines**. Два задания:

1. **build** — 10–20 минут (ставит LibreOffice, собирает интерфейс, пакует образ).
2. **deploy** — 1–3 минуты. В конце лога строка `Приложение - https://deckgen-fiudeus.kubit.internal`.

Обе зелёные галочки — готово.

## Шаг 8. Проверить

- Открыть **https://deckgen-fiudeus.kubit.internal** — интерфейс «Цифровой дизайнер презентаций».
- Открыть **https://deckgen-fiudeus.kubit.internal/api/health**: `"llm": true` и `"llm_model": "qwen38-27b-fp8"`
  — модель подключена. В интерфейсе вверху написано «модель: qwen38-27b-fp8».
- Сценарий: шаблон «VK WorkSpace…» → брендбук «oblakopro» → пример «ОблакоПро — итоги 2026 года» →
  «Сгенерировать 3 варианта». Через ~1 минуту — три варианта с кнопками PPTX и HTML. В строке результата
  должно быть «режим llm» (если «режим offline» — модель недоступна, см. ниже).

## Если что-то пошло не так

| что видно | причина | что делать |
|---|---|---|
| конвейер не запустился после пуша | пуш не в `main` | `git push origin final-improvements:main` |
| `build`: `OOMKilled` / killed | не хватило памяти раннеру | в `.gitlab-ci.yml` у `build` поднять `KUBERNETES_MEMORY_LIMIT` до `"12Gi"`, закоммитить, запушить |
| `build`: ошибка скачивания `node:20-slim` / `python:3.12-slim` | зеркало Docker Hub недоступно | перезапустить задание (Retry); если стабильно — написать администратору КУБИТ |
| `deploy`: `error: You must be logged in` / `Unauthorized` | `KUBE_TOKEN` не дошёл до задания | проверить шаг 5 (main защищена) и что значение вставлено целиком |
| `deploy`: `certificate signed by unknown authority` | `KUBE_CA` заведён как Variable, а не File | пересоздать `KUBE_CA` с типом **File** |
| `deploy` висит на `rollout status`, потом падает; под в `ImagePullBackOff` | нет deploy token | шаг 4, имя ровно `gitlab-deploy-token` |
| `deploy`: `forbidden … violates PodSecurity` | — | не должно быть (контейнер уже не от root); прислать лог разработчику |
| `deploy`: `exceeded quota` | не хватает квоты пространства | в `k8s/app.yaml` уменьшить `limits` (например `cpu: "1"`, `memory: 3Gi`) или написать администратору |
| сайт открывается, но «режим offline», `/api/health` → `"llm": false` | не заведены `LLM_*` или кластер не выходит в интернет к API организаторов | проверить переменные шага 3; если заведены — кластер не видит внешний адрес, попросить у администратора КУБИТ доступ или адрес внутреннего сервера инференса и вписать его в `LLM_BASE_URL` (+ его ключ в `LLM_API_KEY`), затем **Build → Pipelines → Run pipeline** на `main` |
| нужно поменять переменную | — | изменить в Settings → CI/CD → Variables, затем **Run pipeline** на `main` (пересобирать код не нужно, но задание build всё равно пройдёт) |

Журналы приложения (из терминала рабочего места ML в портале КУБИТ):

```bash
curl -sLo ~/.local/bin/kubectl https://dl.k8s.io/release/v1.36.5/bin/linux/amd64/kubectl && chmod +x ~/.local/bin/kubectl
export KUBE_TOKEN='значение KUBE_TOKEN из КУБИТ_переменные_CI.txt'
kubectl --server=https://kubernetes.default.svc \
  --certificate-authority=/var/run/secrets/kubernetes.io/serviceaccount/ca.crt \
  --token="$KUBE_TOKEN" -n u-fiudeus logs deploy/deckgen --tail=100
```

## Срок действия

`KUBE_TOKEN` действует до октября 2027. Если его отозвать в портале («Отключить») или выпустить новый
(«Новый токен»), новое значение нужно вписать в переменную `KUBE_TOKEN` и запустить конвейер.

## Обновить приложение потом

Любой пуш в `main` пересобирает и перевыкладывает приложение:

```bash
git add -A && git commit -m "что поменяли" && git push origin HEAD:main
```

Результаты прогонов (сгенерированные презентации) лежат на томе `deckgen-data` и при обновлении не пропадают.
