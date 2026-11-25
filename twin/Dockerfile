# Build from the repo root:  docker compose build twin
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY twin twin
ENV MQTT_HOST=broker PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "-m", "twin.service"]