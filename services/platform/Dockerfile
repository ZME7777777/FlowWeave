FROM docker:29.6.1-cli@sha256:862099ada15c669000bef53aa4cb9d821262829f45b0dda2159ccb276443043b AS docker_cli

FROM python:3.12.11-slim-bookworm@sha256:519591d6871b7bc437060736b9f7456b8731f1499a57e22e6c285135ae657bf7 AS baseline_check
WORKDIR /baseline-check
COPY infra/openhands/sync_baseline.py infra/openhands/fetch_source.py infra/openhands/source.lock.json infra/openhands/Dockerfile infra/openhands/contract_check.py infra/openhands/openhands-source-provenance.json ./infra/openhands/
COPY infra/openhands/vendor/ ./infra/openhands/vendor/
COPY services/platform/src/talos/shared/domain/openhands.py ./services/platform/src/talos/shared/domain/openhands.py
RUN python infra/openhands/sync_baseline.py && touch /baseline-verified

FROM python:3.12.11-slim-bookworm@sha256:519591d6871b7bc437060736b9f7456b8731f1499a57e22e6c285135ae657bf7 AS builder
WORKDIR /app
RUN sed -i \
      -e 's|http://deb.debian.org|https://deb.debian.org|g' \
      /etc/apt/sources.list.d/debian.sources \
 && apt-get -o Acquire::Retries=5 update \
 && apt-get -o Acquire::Retries=5 install -y --no-install-recommends build-essential ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir uv==0.7.8
COPY services/platform/pyproject.toml services/platform/uv.lock ./
RUN uv sync --frozen --no-dev --no-cache --no-install-project

FROM python:3.12.11-slim-bookworm@sha256:519591d6871b7bc437060736b9f7456b8731f1499a57e22e6c285135ae657bf7 AS runtime
WORKDIR /app
RUN sed -i \
      -e 's|http://deb.debian.org|https://deb.debian.org|g' \
      /etc/apt/sources.list.d/debian.sources \
 && apt-get -o Acquire::Retries=5 update \
 && apt-get -o Acquire::Retries=5 install -y --no-install-recommends curl ca-certificates git vim \
 && rm -rf /var/lib/apt/lists/*
COPY --from=builder /app/.venv /app/.venv
COPY --from=docker_cli /usr/local/bin/docker /usr/bin/docker
COPY services/platform/alembic.ini ./alembic.ini
COPY services/platform/migrations ./migrations
COPY services/platform/src ./src
COPY --from=baseline_check /baseline-verified ./baseline-verified
# The Environment publish verifier must be supplied by this fixed control-plane
# image. A user Setup image can contain an older /runtime/contract_check.py.
COPY infra/openhands/contract_check.py ./contract_check.py
# The final Environment governance layer also replaces historical Runtime
# provenance before validation.
COPY infra/openhands/openhands-source-provenance.json ./openhands-source-provenance.json
ENV PATH="/app/.venv/bin:$PATH" PYTHONPATH=/app/src
RUN useradd --create-home --uid 10001 flowweave \
 && mkdir -p /data/artifacts /data/workspaces \
 && chown -R flowweave:flowweave /app /data
USER flowweave
EXPOSE 8080
CMD ["uvicorn", "talos.bootstrap.api:create_app", "--host", "0.0.0.0", "--port", "8080", "--factory"]
