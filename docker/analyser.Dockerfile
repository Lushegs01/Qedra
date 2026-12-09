# QEDRA analyser image: runs untrusted Solidity projects under qedra.sandbox (no network, read-only source).
# Every external artefact is pinned by version AND checksum (D-008, D-024..D-026). Nothing is downloaded at run time.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# --- toolchain pins (M1) ---------------------------------------------------------------------------------------
# Foundry: release tarball; sha256 recorded at first download (GitHub attestation not verifiable offline; D-024).
ARG FOUNDRY_VERSION=v1.10.1
ARG FOUNDRY_SHA256=577ba5548f74748c7e75bd324a98084b8812b1a34001b5c9527c832975ad06bc
# solc: sha256 from the official binaries.soliditylang.org list.json (D-025).
ARG SOLC_0839=solc-linux-amd64-v0.8.39+commit.ce47f2c8
ARG SOLC_0839_SHA256=b8b0642d46838575d3177628b685564b52f51f2aee546cb4dce781951d23c666
ARG SOLC_0825=solc-linux-amd64-v0.8.25+commit.b61c2a91
ARG SOLC_0825_SHA256=c42aada7a52057ddbed93ec011235e256c564c440b68dbaac5ae482babbb3d6d
ARG SOLC_0820=solc-linux-amd64-v0.8.20+commit.a1b79de6
ARG SOLC_0820_SHA256=0479d44fdf9c501c25337fdc540419f1593b884a87b47f023da4f1c700fda782
# forge-std: pinned commit of tag v1.17.0 (dual MIT / Apache-2.0); lives in /opt/deps, never in analysed repos.
ARG FORGE_STD_COMMIT=f3dae6e6ee381f25eb6a246f7da9b85c91a68219

COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv

# Optional extra CA (e.g. a corporate TLS proxy) is mounted as a build secret, never stored in the image:
#   docker build --secret id=extra_ca,src=/path/ca.crt ...
RUN --mount=type=secret,id=extra_ca,required=false \
    set -eu; \
    if [ -f /run/secrets/extra_ca ]; then export CURL_CA_BUNDLE=/run/secrets/extra_ca GIT_SSL_CAINFO=/run/secrets/extra_ca; fi; \
    apt-get update -qq && apt-get install -y -qq --no-install-recommends curl ca-certificates git >/dev/null; \
    curl -sSfL -o /tmp/foundry.tgz \
      "https://github.com/foundry-rs/foundry/releases/download/${FOUNDRY_VERSION}/foundry_${FOUNDRY_VERSION}_linux_amd64.tar.gz"; \
    echo "${FOUNDRY_SHA256}  /tmp/foundry.tgz" | sha256sum -c -; \
    mkdir -p /opt/foundry/bin && tar -xzf /tmp/foundry.tgz -C /opt/foundry/bin && rm /tmp/foundry.tgz; \
    mkdir -p /opt/solc; \
    curl -sSfL -o /opt/solc/solc-0.8.39 "https://binaries.soliditylang.org/linux-amd64/${SOLC_0839}"; \
    echo "${SOLC_0839_SHA256}  /opt/solc/solc-0.8.39" | sha256sum -c -; \
    curl -sSfL -o /opt/solc/solc-0.8.25 "https://binaries.soliditylang.org/linux-amd64/${SOLC_0825}"; \
    echo "${SOLC_0825_SHA256}  /opt/solc/solc-0.8.25" | sha256sum -c -; \
    curl -sSfL -o /opt/solc/solc-0.8.20 "https://binaries.soliditylang.org/linux-amd64/${SOLC_0820}"; \
    echo "${SOLC_0820_SHA256}  /opt/solc/solc-0.8.20" | sha256sum -c -; \
    chmod 0755 /opt/solc/*; \
    mkdir -p /opt/deps/forge-std && cd /opt/deps/forge-std && git init -q && \
      git fetch -q --depth 1 https://github.com/foundry-rs/forge-std "${FORGE_STD_COMMIT}" && \
      git checkout -q FETCH_HEAD && test "$(git rev-parse HEAD)" = "${FORGE_STD_COMMIT}" && rm -rf .git; \
    apt-get purge -y -qq git >/dev/null && apt-get autoremove -y -qq >/dev/null && rm -rf /var/lib/apt/lists/*; \
    chmod -R a+rX /opt/foundry /opt/solc /opt/deps

# Halmos 0.3.3 in its OWN venv: it pins z3-solver 4.12.6.0, which must not leak into QEDRA's env (D-033).
# Every dependency is hash-locked (docker/halmos-requirements.txt). yices comes from the yices-solver wheel, so
# halmos never needs its runtime solver download (which would fail in the sandbox anyway; D-034).
COPY docker/halmos-requirements.txt /tmp/halmos-requirements.txt
RUN --mount=type=secret,id=extra_ca,required=false \
    set -eu; \
    if [ -f /run/secrets/extra_ca ]; then export SSL_CERT_FILE=/run/secrets/extra_ca UV_SYSTEM_CERTS=1; fi; \
    uv venv -q -p /usr/local/bin/python3.12 /opt/halmos; \
    VIRTUAL_ENV=/opt/halmos uv pip install -q --require-hashes --no-deps -r /tmp/halmos-requirements.txt; \
    rm /tmp/halmos-requirements.txt; \
    mkdir -p /opt/qedra-halmos && printf '[global]\n' > /opt/qedra-halmos/halmos.toml; \
    chmod -R a+rX /opt/halmos /opt/qedra-halmos

# Slither 0.11.6 + solc-select 1.2.0 in their OWN venv: web3/eth-* and their own pydantic pin must not leak into
# QEDRA's env (D-038). Hash-locked (docker/slither-requirements.txt).
# solc-select is NOT allowed to download: its artifacts dir is filled from the already sha256-verified /opt/solc
# binaries above, so there is exactly one pinned source of compilers (D-039). Its `solc` shim auto-installs
# "latest" from the network only when NO version is installed, which can therefore never happen here (S-8).
COPY docker/slither-requirements.txt /tmp/slither-requirements.txt
RUN --mount=type=secret,id=extra_ca,required=false \
    set -eu; \
    if [ -f /run/secrets/extra_ca ]; then export SSL_CERT_FILE=/run/secrets/extra_ca UV_SYSTEM_CERTS=1; fi; \
    uv venv -q -p /usr/local/bin/python3.12 /opt/slither; \
    VIRTUAL_ENV=/opt/slither uv pip install -q --require-hashes --no-deps -r /tmp/slither-requirements.txt; \
    rm /tmp/slither-requirements.txt; \
    for v in 0.8.39 0.8.25 0.8.20; do \
      mkdir -p /opt/slither/.solc-select/artifacts/solc-$v; \
      cp /opt/solc/solc-$v /opt/slither/.solc-select/artifacts/solc-$v/solc-$v; \
    done; \
    printf '0.8.39' > /opt/slither/.solc-select/global-version; \
    chmod -R a+rX /opt/slither

ENV PATH="/opt/foundry/bin:${PATH}" \
    FOUNDRY_DISABLE_NIGHTLY_WARNING=1

WORKDIR /opt/qedra
COPY pyproject.toml uv.lock README.md ./
COPY qedra ./qedra
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -f /run/secrets/extra_ca ]; then export SSL_CERT_FILE=/run/secrets/extra_ca UV_SYSTEM_CERTS=1; fi; \
    uv sync --locked --no-dev && chmod -R a+rX /opt/qedra
ENV PATH="/opt/qedra/.venv/bin:${PATH}" \
    HOME=/tmp

USER 65534:65534
WORKDIR /src
ENTRYPOINT ["qedra"]
