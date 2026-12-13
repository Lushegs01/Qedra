# QEDRA application image: `qedra guard serve` (Guard gateway) and `qedra api serve` (Verify scans and policy
# analysis). Scans run in the separate analyser image (analyser.Dockerfile) through the host's Docker daemon, so
# this image carries a Docker CLI but no Docker daemon. Base images and the Docker CLI are pinned (D-009, D-152).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

COPY --from=ghcr.io/astral-sh/uv:0.11.32@sha256:df4cae8f3a96d175e2e5f992e597550000edbe78fdc2594d5cd8de1a217f504c /uv /usr/local/bin/uv

# Docker CLI (static build). download.docker.com publishes no checksum for these files; the SHA-256 below was
# recorded when the version was pinned (D-152) and any change to the file fails the build.
# Optional extra CA (e.g. a corporate TLS proxy) is mounted as a build secret, never stored in the image:
#   docker build --secret id=extra_ca,src=/path/ca.crt ...
ARG DOCKER_CLI_VERSION=29.10.2
ARG DOCKER_CLI_SHA256=6813af07af22b513006ef8c5a06ce9de8e19342274fdd300999ebd11ef5501d9
RUN --mount=type=secret,id=extra_ca,required=false \
    set -eu; \
    if [ -f /run/secrets/extra_ca ]; then export SSL_CERT_FILE=/run/secrets/extra_ca; fi; \
    python -c "import urllib.request,sys; urllib.request.urlretrieve(sys.argv[1], '/tmp/docker.tgz')" \
      "https://download.docker.com/linux/static/stable/x86_64/docker-${DOCKER_CLI_VERSION}.tgz"; \
    echo "${DOCKER_CLI_SHA256}  /tmp/docker.tgz" | sha256sum -c -; \
    tar -xzf /tmp/docker.tgz -C /tmp docker/docker; \
    install -m 0755 /tmp/docker/docker /usr/local/bin/docker; \
    rm -rf /tmp/docker /tmp/docker.tgz

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -f /run/secrets/extra_ca ]; then export SSL_CERT_FILE=/run/secrets/extra_ca UV_SYSTEM_CERTS=1; fi; \
    uv sync --locked --no-dev --extra postgres --no-install-project
COPY qedra ./qedra
COPY examples ./examples
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -f /run/secrets/extra_ca ]; then export SSL_CERT_FILE=/run/secrets/extra_ca UV_SYSTEM_CERTS=1; fi; \
    uv sync --locked --no-dev --extra postgres

RUN useradd --system --uid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin qedra
ENV PATH="/app/.venv/bin:${PATH}" HOME=/tmp
USER qedra
ENTRYPOINT ["qedra"]
CMD ["--help"]
