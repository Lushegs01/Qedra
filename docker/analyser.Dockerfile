# QEDRA analyser image: runs untrusted Solidity projects under qedra.sandbox (no network, read-only source).
# M0: Python core only. M1 adds pinned Foundry, Halmos, Slither and solc-select after the toolchain spike.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv
WORKDIR /opt/qedra
COPY pyproject.toml uv.lock README.md ./
COPY qedra ./qedra
# Optional extra CA (e.g. a corporate TLS proxy) is mounted as a build secret, never stored in the image:
#   docker build --secret id=extra_ca,src=/path/ca.crt ...
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -f /run/secrets/extra_ca ]; then export SSL_CERT_FILE=/run/secrets/extra_ca UV_SYSTEM_CERTS=1; fi; \
    uv sync --locked --no-dev && chmod -R a+rX /opt/qedra
ENV PATH="/opt/qedra/.venv/bin:${PATH}"
USER 65534:65534
ENTRYPOINT ["qedra"]
