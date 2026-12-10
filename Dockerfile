# syntax=docker/dockerfile:1
# =============================================================================
#  Tabsit - production image for blitz.cloud (works on any Docker host too)
#
#  What this image does:
#   - runs the FastAPI app and serves the static frontend from the same process
#   - listens on 0.0.0.0:8000 and declares it with EXPOSE, so blitz.cloud
#     routes traffic to 8000 without anyone typing a port
#   - runs as a non-root user (uid 10001)
#   - keeps the SQLite database and the uploads in /data, declared as a volume,
#     so a restart or a sleep/wake cycle does not lose them
#   - installs no torch and no sentence-transformers: the app runs with
#     TABSIT_EMBEDDER=hash, which is what fits in 512 MB of RAM
#
#  Expected repository layout (the Tabsit project root):
#     requirements.txt
#     app/            (FastAPI package, app/main.py holds "app")
#     frontend/       (static HTML/CSS/JS)
#     Dockerfile      (this file)
# =============================================================================
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000 \
    TABSIT_DATA_DIR=/data \
    TABSIT_STATIC_DIR=/app/frontend \
    TABSIT_LLM_BACKEND=groq \
    TABSIT_EMBEDDER=hash \
    TABSIT_SESSION_COOKIE_SECURE=true \
    TABSIT_MAX_UPLOAD_MB=25 \
    TABSIT_VISION_MAX_PAGES=10

WORKDIR /app

# libgomp1: OpenMP runtime that the numpy / pillow wheels expect on slim.
# ca-certificates: HTTPS calls to api.groq.com.
# passwd: gives us useradd on the slim base.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates libgomp1 passwd \
 && rm -rf /var/lib/apt/lists/*

# Dependencies first, so a code change does not reinstall them.
# The grep keeps torch / sentence-transformers out even if a requirements.txt
# still lists them: with TABSIT_EMBEDDER=hash nothing imports them, and they
# would add about 2 GB and blow the free plan's memory. If you ever switch the
# embedder back to the local model, delete the grep and install the file as is.
COPY requirements.txt ./requirements.txt
RUN grep -viE 'sentence-transformers|^[[:space:]]*torch' requirements.txt \
      | sed -E 's/^[[:space:]]*pillow[-_]heif([[:space:]]*[=<>!~].*)?$/pillow-heif==1.8.1/I' \
      > /tmp/requirements-runtime.txt \
 && pip install --no-cache-dir -r /tmp/requirements-runtime.txt \
 && rm -f /tmp/requirements-runtime.txt

# Only the two folders the app needs. A local data/ folder or a .env file in the
# repository is never copied into the image.
COPY app ./app
COPY frontend ./frontend

# Non-root runtime user, and a data directory the app can write to.
# 0777 matters: the platform mounts an empty volume over /data on the first
# start, and Docker seeds that volume from this directory, so the app user keeps
# write access there.
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin tabsit \
 && mkdir -p /data \
 && chown -R tabsit:tabsit /app \
 && chmod 0777 /data

VOLUME ["/data"]

USER tabsit

EXPOSE 8000

# blitz.cloud checks the port itself; this line is for anyone running the image
# elsewhere (Docker, a VPS).
HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

# The port is fixed at 8000 on purpose: blitz.cloud reads EXPOSE from the image
# and sends traffic there. --proxy-headers keeps cookies and links correct
# behind the platform's HTTPS proxy.
CMD ["uvicorn", "app.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--proxy-headers", \
     "--forwarded-allow-ips", "*"]
