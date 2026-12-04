# Website image for Cloud Run: the React app and the /api forwarder (web/server.py). No personal data.
# Build from the repository root: docker build -f infra/cloud/web.Dockerfile -t web .
FROM node:22.23.0-slim AS build
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/index.html web/vite.config.js ./
COPY web/src ./src
RUN npm run build

FROM python:3.12.10-slim
ARG SOURCE_REVISION=unknown
ENV SOURCE_REVISION=${SOURCE_REVISION} PORT=8080 PYTHONUNBUFFERED=1
WORKDIR /app
COPY web/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY web/server.py server.py
COPY --from=build /web/dist ./dist
USER nobody
CMD ["sh", "-c", "exec uvicorn server:from_environment --factory --host 0.0.0.0 --port ${PORT} --no-access-log"]
