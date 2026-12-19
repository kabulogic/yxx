FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml .
COPY src ./src
COPY migrations ./migrations
COPY docs/markdown ./docs/markdown
COPY pi-runtime ./pi-runtime
COPY alembic.ini .

RUN pip install --index-url https://mirrors.ivolces.com/pypi/simple \
    --trusted-host mirrors.ivolces.com \
    --timeout 300 \
    --retries 10 \
    --no-cache-dir .

EXPOSE 8000

CMD ["uvicorn", "feishu_ops.main:app", "--host", "0.0.0.0", "--port", "8000"]
