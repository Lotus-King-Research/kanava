FROM node:24-bookworm-slim AS node
FROM python:3.12-slim-trixie AS build
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm
WORKDIR /app
COPY . .
RUN pip install --no-cache-dir . && npm ci --ignore-scripts && python scripts/export_contracts.py && npm run build --ignore-scripts && npm prune --omit=dev --ignore-scripts

FROM python:3.12-slim-trixie
ARG CODEX_VERSION=0.160.0
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git openssh-client curl bubblewrap \
    && curl -fsSL "https://github.com/openai/codex/releases/download/rust-v${CODEX_VERSION}/codex-x86_64-unknown-linux-musl.tar.gz" -o /tmp/codex.tgz \
    && echo "306865417d4ee7a927785852910a527f41e1e159add390ac5ae3accb67d44a13  /tmp/codex.tgz" | sha256sum -c - \
    && tar -xzf /tmp/codex.tgz -C /tmp && mv /tmp/codex-x86_64-unknown-linux-musl /usr/local/bin/codex \
    && curl -fsSL "https://github.com/openai/codex/releases/download/rust-v${CODEX_VERSION}/codex-code-mode-host-x86_64-unknown-linux-musl.tar.gz" -o /tmp/codex-code-mode-host.tgz \
    && echo "ac6cd6288f0e39f46a33eba1cfd37711651f14f33dbc73d6a1b82eb45e038cac  /tmp/codex-code-mode-host.tgz" | sha256sum -c - \
    && tar -xzf /tmp/codex-code-mode-host.tgz -C /tmp && mv /tmp/codex-code-mode-host-x86_64-unknown-linux-musl /usr/local/bin/codex-code-mode-host \
    && chmod 755 /usr/local/bin/codex /usr/local/bin/codex-code-mode-host && rm -rf /tmp/codex.tgz /tmp/codex-code-mode-host.tgz /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home kanava
WORKDIR /app
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=build /app/node_modules /app/node_modules
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/kanava-browsers
RUN node node_modules/playwright/cli.js install --with-deps chromium --only-shell && rm -rf /var/lib/apt/lists/*
COPY --from=build /app/kanava /app/kanava
COPY --from=build /app/frontend/dist /app/frontend/dist
COPY --from=build /app/pyproject.toml /app/pyproject.toml
COPY --from=build /app/frontend/public/fonts /app/frontend/public/fonts
RUN pip install --no-cache-dir . && mkdir -p /var/lib/kanava && chown kanava:kanava /var/lib/kanava
USER kanava
ENV KANAVA_SERVER_ROOT=/var/lib/kanava CODEX_HOME=/var/lib/kanava/codex
CMD ["python", "-m", "kanava", "serve", "--root", "/var/lib/kanava", "--origin", "https://translate.padma.io", "--host", "0.0.0.0"]
