# Supervisor no longer passes BUILD_FROM, so the base image is pinned here.
FROM python:3.12-alpine
RUN pip3 install --no-cache-dir aiohttp==3.11.18 pywebpush==2.0.3 paho-mqtt==2.1.0
COPY app /app
CMD ["python3", "-u", "/app/server.py"]
