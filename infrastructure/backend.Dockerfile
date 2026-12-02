# Backend image, two targets:
#   dev  (docker-compose.yml):      dev tools, source mounted, auto-reload
#   prod (docker-compose.prod.yml): runtime deps only, code baked in, non-root, no reload
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

FROM base AS dev
COPY requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY . .
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]

FROM base AS prod
RUN useradd --system --uid 10001 --no-create-home app
COPY app ./app
USER app
EXPOSE 8000
# X-Forwarded-For is trusted only from FORWARDED_ALLOW_IPS (uvicorn reads it; default 127.0.0.1,
# i.e. no one). The prod compose file sets it, because there only the web container reaches us.
ENV FORWARDED_ALLOW_IPS=127.0.0.1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", \
     "--proxy-headers", "--no-server-header"]
