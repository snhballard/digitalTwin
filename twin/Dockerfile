# Build from the repo root:  docker compose build twin
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY twin twin
# The twin only needs the model definition; trained models are mounted (docker-compose.yml)
COPY ml/model.py ml/model.py
ENV MQTT_HOST=broker PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "-m", "twin.service"]