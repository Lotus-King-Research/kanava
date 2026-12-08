FROM node:24-bookworm-slim@sha256:f3690d9da7fcdea20facb2f14f08cbd0f6e442164d8b4bae44f11e850597b48f AS node
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS build
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm
WORKDIR /app
RUN npm install --prefix /opt/claude --no-audit --no-fund @anthropic-ai/claude-code@2.1.335
COPY . .
RUN pip install --no-cache-dir . && npm ci --ignore-scripts && python scripts/export_contracts.py && npm run build --ignore-scripts && npm prune --omit=dev --ignore-scripts

FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git openssh-client curl bubblewrap procps \
    && ps -p $$ -o command= >/dev/null \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home kanava
WORKDIR /app
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=build /app/node_modules /app/node_modules
COPY --from=build /opt/claude /opt/claude
RUN ln -s /opt/claude/node_modules/.bin/claude /usr/local/bin/claude && claude --version
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/kanava-browsers
RUN node node_modules/playwright/cli.js install --with-deps chromium --only-shell && rm -rf /var/lib/apt/lists/*
COPY --from=build /app/kanava /app/kanava
COPY --from=build /app/frontend/dist /app/frontend/dist
COPY --from=build /app/pyproject.toml /app/pyproject.toml
COPY --from=build /app/frontend/public/fonts /app/frontend/public/fonts
RUN pip install --no-cache-dir . && mkdir -p /var/lib/kanava && chown kanava:kanava /var/lib/kanava
RUN curl -fsSL --max-time 30 https://raw.githubusercontent.com/openai/codex/2c1b4c7c357fd03979bcc27cc6e256a71f6cf2f3/scripts/install/install.sh \
    -o /usr/local/share/codex-install.sh
COPY --chmod=755 deploy/refresh-codex /usr/local/bin/kanava-refresh-codex
USER kanava
ENV PATH=/home/kanava/.local/bin:$PATH KANAVA_CODEX_UPDATER=/usr/local/bin/kanava-refresh-codex
RUN "$KANAVA_CODEX_UPDATER"
ENV KANAVA_SERVER_ROOT=/var/lib/kanava CODEX_HOME=/var/lib/kanava/codex CLAUDE_CONFIG_DIR=/var/lib/kanava/claude
CMD ["python", "-m", "kanava", "serve", "--root", "/var/lib/kanava", "--origin", "https://translate.padma.io", "--host", "0.0.0.0"]
