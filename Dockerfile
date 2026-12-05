# Stage 1: build web/ if it exists, else leave an empty dist.
FROM node:22-slim AS web
WORKDIR /src
COPY . .
RUN if [ -f web/package.json ]; then \
      cd web && (npm ci || npm install) && npm run build; \
    else \
      mkdir -p web/dist; \
    fi

# Stage 2: Python server.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PORT=8080
WORKDIR /app
COPY server/requirements.txt server/requirements.txt
RUN pip install --no-cache-dir -r server/requirements.txt
COPY server server
COPY docs/samples docs/samples
COPY packs packs
COPY --from=web /src/web/dist web/dist
CMD exec uvicorn server.main:app --host 0.0.0.0 --port ${PORT}
