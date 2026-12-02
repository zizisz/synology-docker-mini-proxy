ARG PYTHON_IMAGE=python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
FROM ${PYTHON_IMAGE} AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 LISTEN_HOST=0.0.0.0 PORT=5080
WORKDIR /app
COPY proxy.py healthcheck.py VERSION LICENSE THIRD_PARTY_NOTICES.md ./
COPY licenses/ ./licenses/
USER 65532:65532

FROM base AS test
COPY tests/ ./tests/
RUN python -m unittest discover -s tests -v

FROM base AS runtime
ARG VERSION=0.1.5
LABEL org.opencontainers.image.title="synology-docker-mini-proxy" \
      org.opencontainers.image.description="Read-only streaming Docker Hub gateway for Synology Container Manager" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.licenses="MIT"
EXPOSE 5080
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 CMD ["python", "healthcheck.py"]
CMD ["python", "proxy.py"]
