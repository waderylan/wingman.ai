# Coordinator image for Cloud Run. Build from the repository root:
#   docker build -f infra/cloud/Dockerfile -t coordinator .
FROM node:22.23.2-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/index.html web/vite.config.js ./
COPY web/src ./src
RUN npm run build

FROM python:3.12.10-slim
WORKDIR /app
COPY coordinator/requirements.txt coordinator/requirements.txt
RUN pip install --no-cache-dir -r coordinator/requirements.txt
COPY schemas ./schemas
COPY coordinator ./coordinator
COPY --from=web /web/dist ./web/dist
ENV TASK_QUEUE=cloud PORT=8080 PYTHONUNBUFFERED=1
CMD ["sh", "-c", "exec uvicorn coordinator.app.main:app --host 0.0.0.0 --port ${PORT}"]
