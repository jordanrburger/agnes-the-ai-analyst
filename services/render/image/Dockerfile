ARG AGNES_RENDER_BASE_IMAGE=europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-releases/python:3.13-slim-bf44cdfcb76c@sha256:bf44cdfcb76cd3b41e879bc058fc37ec5872002ccfde7fcb765e218cde0cd79c
FROM ${AGNES_RENDER_BASE_IMAGE}

LABEL agnes.render.contract="1"

RUN apt-get update \
    && apt-get install -y --no-install-recommends chromium fonts-liberation fonts-noto-core fonts-noto-color-emoji ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "playwright==1.60.0"

RUN useradd --create-home --home-dir /home/render --shell /usr/sbin/nologin --uid 10001 render

COPY render_driver.py /opt/agnes-render/render_driver.py

USER 10001:10001
WORKDIR /home/render
ENV HOME=/home/render \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

ENTRYPOINT ["python3", "-I", "/opt/agnes-render/render_driver.py"]
