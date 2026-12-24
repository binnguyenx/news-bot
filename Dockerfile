FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY newsbot/ newsbot/
USER 65534:65534
ENTRYPOINT ["python", "-B", "-m", "newsbot"]
