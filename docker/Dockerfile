# API, worker and egress proxy share one image. The runner adds the Docker command line, and only it does.
FROM python:3.12-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
# Optional: your company's root certificate, if its proxy inspects TLS. See docs/DEVELOPMENT.md.
# A pattern that matches nothing is an error on its own, so a file that always exists goes with it.
COPY sandbox/docker/requirements.sandbox.txt sandbox/docker/extra-ca.cr[t] /tmp/ca/
RUN if [ -f /tmp/ca/extra-ca.crt ]; then cp /tmp/ca/extra-ca.crt /usr/local/share/ca-certificates/; fi && update-ca-certificates
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt PIP_CERT=/etc/ssl/certs/ca-certificates.crt \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
# Dependencies first, so that a code change does not install them again.
COPY pyproject.toml ./
RUN python -c "import tomllib; p = tomllib.load(open('pyproject.toml', 'rb'))['project']; print('\n'.join(p['dependencies'] + p['optional-dependencies']['embeddings']))" > /tmp/requirements.txt \
 && pip install --no-cache-dir -r /tmp/requirements.txt
COPY alembic.ini ./
COPY agents agents
COPY backend backend
COPY database database
COPY evaluation evaluation
COPY integrations integrations
COPY memory memory
COPY monitoring monitoring
COPY orchestration orchestration
COPY sandbox sandbox
COPY tests/scenarios tests/scenarios
COPY tools tools
# The services do not run as root, and a checkout can be readable by its owner only.
RUN chmod -R a+rX /app

FROM base AS app
RUN useradd --uid 10002 --create-home devforce \
 && install -d -o devforce -g devforce /data/workspaces /data/models /data/imports
USER devforce

FROM docker:29-cli AS docker-cli

FROM base AS runner
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/docker-buildx /usr/local/libexec/docker/cli-plugins/docker-buildx
CMD ["uvicorn", "sandbox.execution.runner:app", "--host", "0.0.0.0", "--port", "8090", "--no-access-log"]
