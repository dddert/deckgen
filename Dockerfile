# API + пайплайн + LibreOffice (рендер PNG/PDF для VLM-аудита). Модель — внешний сервер инференса (LLM_BASE_URL).
# Запуск не от root (кластер КУБИТ: Pod Security restricted, runAsUser 1000). Всё, что пишется, — в /data (том).
FROM node:20-slim AS web
WORKDIR /web
COPY web/package*.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-impress fonts-dejavu fonts-liberation curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir -e ".[docs]"
COPY . .
COPY --from=web /web/dist ./web/dist
RUN python scripts/fetch_fonts.py data/templates || true
# пользователь 1000: результаты и кэш разбора — /data/outputs (постоянный том), профиль LibreOffice — HOME в /tmp
RUN useradd --uid 1000 --create-home --home-dir /home/app app \
    && mkdir -p /data/outputs && chown -R 1000:1000 /data
ENV API_HOST=0.0.0.0 API_PORT=8080 DECKGEN_OUTPUTS=/data/outputs HOME=/tmp PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8
USER 1000
EXPOSE 8080
CMD ["deckgen", "serve", "--host", "0.0.0.0", "--port", "8080"]
