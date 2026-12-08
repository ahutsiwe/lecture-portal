# Библиотека лекций: один маленький образ, только стандартная библиотека Python.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOST=0.0.0.0 \
    PORT=8080 \
    DATA_DIR=/data

# Сервер работает не от root. Номер 10001 нужен, чтобы папке data на сервере можно было выдать права (docs/DEPLOY.md).
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin portal \
 && mkdir /data && chown 10001:10001 /data

WORKDIR /app
COPY server.py ./
COPY static ./static

USER 10001
VOLUME /data
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python3", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=3).status == 200 else 1)"]

CMD ["python3", "server.py"]
