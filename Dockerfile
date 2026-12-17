FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=7860 \
    TRUST_PROXY=1

RUN useradd -m -u 1000 appuser

WORKDIR /app
COPY backend ./backend
COPY frontend ./frontend
COPY .env.example ./.env.example

RUN mkdir -p /app/data /app/logs && chown -R appuser:appuser /app

USER appuser
EXPOSE 7860

CMD ["python", "backend/main.py"]
