FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock

COPY . .

RUN useradd -m app \
    && mkdir -p /app/data /app/log \
    && chown -R app:app /app
USER app

CMD ["python", "run_bot.py"]