FROM python:3.12-slim
WORKDIR /app
COPY server/requirements.txt server/requirements.txt
RUN pip install --no-cache-dir -r server/requirements.txt
COPY cli cli
COPY server server
WORKDIR /app/server
ENV CP_DATA_DIR=/data
EXPOSE 8000
# Listens on $PORT when the host sets it (Railway does), else 8000. The host's proxy
# sets the client address, which the rate limits use.
CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips '*'"]
