ARG BUILD_FROM
FROM $BUILD_FROM
RUN apk add --no-cache python3 py3-pip py3-aiohttp py3-cryptography py3-requests \
 && pip3 install --no-cache-dir --break-system-packages pywebpush==2.0.3 paho-mqtt==2.1.0
COPY app /app
CMD ["python3", "/app/server.py"]
