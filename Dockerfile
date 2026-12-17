FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && useradd --create-home --uid 10001 bot && mkdir -p /data && chown bot /data
COPY perp_bot ./perp_bot
USER bot
CMD ["python", "-m", "perp_bot"]
