FROM python:3.12-slim
WORKDIR /app
COPY server/requirements.txt server/requirements.txt
RUN pip install --no-cache-dir -r server/requirements.txt
COPY cli cli
# gitleaks reads every upload for secrets. The cli names the release and its checksum,
# so the site and the cli on people's machines run the same one.
RUN XDG_CACHE_HOME=/tmp/fetch COMMONTRACES_NO_UPDATE=1 python cli/commontraces.py gitleaks install \
    && cp /tmp/fetch/commontraces/gitleaks/*/gitleaks /usr/local/bin/gitleaks && rm -rf /tmp/fetch && gitleaks version
ENV COMMONTRACES_GITLEAKS=/usr/local/bin/gitleaks
COPY server server
WORKDIR /app/server
ENV CP_DATA_DIR=/data
EXPOSE 8000
# Listens on $PORT when the host sets it (Railway does), else 8000. Visitor
# addresses for rate limits come from CP_CLIENT_IP_HEADER, not X-Forwarded-For.
CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000}"]
