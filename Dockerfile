FROM python:3.12-slim

LABEL org.opencontainers.image.title="Ankieterm Block Platform" \
      org.opencontainers.image.version="3.3.54" \
      org.opencontainers.image.authors="Edward Szczypka <edward@szczypka.guru>" \
      org.opencontainers.image.description="Generic platform for reusable blocks, typed ProjectGraphs, data, forms, AI and evidence-based reports."

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    SURVEY_STUDIO_STATIC_RENDERER=matplotlib

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential \
      curl \
      fonts-dejavu-core \
      libcairo2 \
      libffi-dev \
      libgdk-pixbuf-2.0-0 \
      libpango-1.0-0 \
      libpangocairo-1.0-0 \
      shared-mime-info \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Full is the production default. Set APP_REQUIREMENTS=requirements_min.txt
# to create a minimal image and install optional packages later from the app.
ARG APP_REQUIREMENTS=requirements.txt
COPY requirements.txt requirements_min.txt ./
RUN case "$APP_REQUIREMENTS" in \
      requirements.txt|requirements_min.txt) ;; \
      *) echo "Unsupported APP_REQUIREMENTS=$APP_REQUIREMENTS" >&2; exit 2 ;; \
    esac \
    && python -m pip install --upgrade pip \
    && pip install -r "$APP_REQUIREMENTS"

COPY . .
RUN useradd --create-home --uid 10001 studio \
    && mkdir -p /app/Projects /app/cache /home/studio/.local \
    && chown -R studio:studio /app /home/studio/.local

# Packages installed by the in-app Packages / Setup panel go to this user site.
# docker-compose.yml persists it as a named volume.
ENV HOME=/home/studio \
    PYTHONUSERBASE=/home/studio/.local \
    PATH=/home/studio/.local/bin:${PATH} \
    PIP_USER=1

USER studio
EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl --fail http://127.0.0.1:8501/_stcore/health || exit 1

CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=8501"]
