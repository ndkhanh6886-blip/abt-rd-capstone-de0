FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DB_PATH=/tmp/abt_rd_service_desk.sqlite3 \
    PORT=7860

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Tao thu muc du lieu va cap quyen ghi cho ca Render va Hugging Face Spaces (non-root uid 1000)
RUN mkdir -p /app/data /tmp && chmod -R 777 /app/data /tmp

EXPOSE 7860

CMD ["sh", "-c", "python scripts/seed_db.py && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860}"]
