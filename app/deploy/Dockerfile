# One Chassis copy in a container. Build from the repository root:
#   docker build -f app/deploy/Dockerfile -t chassis .
# Run:
#   docker run -p 8800:8800 -v chassis-data:/data chassis
FROM node:22-bookworm-slim AS web
WORKDIR /repo
COPY chassis-canvas/chassis-canvas.html chassis-canvas/chassis-canvas.html
COPY app/web app/web
RUN cd app/web && npm install --no-audit --no-fund && apt-get update && apt-get install -y --no-install-recommends python3 \
    && python3 build.py

FROM python:3.12-slim-bookworm
RUN useradd --create-home --uid 10001 chassis && install -d -o chassis -g chassis /data
WORKDIR /app
COPY app/pyproject.toml ./
COPY app/chassis_app chassis_app
RUN pip install --no-cache-dir .
COPY --from=web /repo/app/web/dist web/dist
ENV CHASSIS_DB=/data/chassis.db CHASSIS_WEB_DIR=/app/web/dist PYTHONUNBUFFERED=1
USER chassis
EXPOSE 8800
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8800/healthz').status == 200 else 1)"
CMD ["chassisctl", "serve", "--host", "0.0.0.0", "--port", "8800"]
