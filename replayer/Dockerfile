# Build from the repo root:  docker compose build replayer
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# replay.py imports twin.state, so the twin package is copied too
COPY replayer replayer
COPY twin twin
ENV EVENTS_DIR=/data/events MQTT_HOST=broker
ENTRYPOINT ["python", "-m", "replayer.publisher"]