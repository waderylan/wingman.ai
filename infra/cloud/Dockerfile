# Coordinator image for Cloud Run (JSON API and planner; no UI). Build from the repository root:
#   docker build -f infra/cloud/Dockerfile -t coordinator .
FROM python:3.12.10-slim
ARG SOURCE_REVISION=unknown
ENV SOURCE_REVISION=${SOURCE_REVISION}
WORKDIR /app
COPY coordinator/requirements.txt coordinator/requirements.txt
RUN pip install --no-cache-dir -r coordinator/requirements.txt
COPY schemas ./schemas
COPY domains ./domains
COPY coordinator ./coordinator
COPY web_search.py ./web_search.py
ENV TASK_QUEUE=cloud PORT=8080 PYTHONUNBUFFERED=1
CMD ["sh", "-c", "exec uvicorn coordinator.app.main:app --host 0.0.0.0 --port ${PORT}"]
