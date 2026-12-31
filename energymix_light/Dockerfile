FROM ghcr.io/home-assistant/base-python:3.15-alpine3.22
WORKDIR /app
COPY requirements.txt /tmp/
RUN pip3 install --no-cache-dir -r /tmp/requirements.txt
COPY app/energymix_light ./energymix_light

ENV PYTHONUNBUFFERED=1 \
    S6_KEEP_ENV=1
LABEL io.hass.type="app" io.hass.version="0.1.0" io.hass.arch="aarch64|amd64"
CMD ["python3", "-m", "energymix_light"]
