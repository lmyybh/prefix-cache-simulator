# Build from the repository root:
# docker build -f maas/Dockerfile -t prefix-cache-simulator .
FROM harbor.weizhipin.com/arsenal-ai/python3.12

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY . .

RUN python -m pip install --no-cache-dir .

EXPOSE 8000

ENTRYPOINT ["bash", "/app/maas/run.sh"]
