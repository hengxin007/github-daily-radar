FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai \
    RADAR_ROOT=/app \
    RADAR_DATA_DIR=/app/data

WORKDIR /app

# Install CJK fonts (Noto Sans CJK SC), libatomic1 (for Playwright Node driver), and timezone data
RUN apt-get update && apt-get install -y --no-install-recommends \
        tzdata \
        libatomic1 \
        fonts-noto-cjk \
        fonts-noto-color-emoji \
        ca-certificates \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime \
    && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt pyproject.toml ./
RUN pip install --upgrade pip \
    && pip install -r requirements.txt \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

COPY config.yaml ./
COPY src ./src
RUN pip install --no-deps .

VOLUME ["/app/data"]

ENTRYPOINT ["github-radar"]
CMD ["--daemon"]
