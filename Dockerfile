FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/data \
    RWH_DATA=/data \
    RWH_PORT=8090 \
    TZ=Europe/Berlin

RUN apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY *.py ./

VOLUME /data
EXPOSE 8090
CMD ["python", "server.py"]
