FROM node:22-bookworm-slim

# Claude Code (misma version con la que se probo) + Python para el agente
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates curl tini git gh \
 && rm -rf /var/lib/apt/lists/* \
 && npm install -g @anthropic-ai/claude-code@2.1.326 \
 && npm cache clean --force

# Engram (memoria por proyecto, servidor MCP): binario oficial con su suma de verificacion
ARG TARGETARCH
ARG ENGRAM_VERSION=3.7.2
RUN set -e; f="engram_${ENGRAM_VERSION}_linux_${TARGETARCH}.tar.gz"; u="https://github.com/Gentleman-Programming/engram/releases/download/v${ENGRAM_VERSION}"; \
    cd /tmp && curl -fsSL -O "$u/$f" && curl -fsSL -O "$u/checksums.txt" \
 && grep " $f\$" checksums.txt | sha256sum -c - \
 && tar -xzf "$f" -C /usr/local/bin engram && rm -f "$f" checksums.txt && engram version

WORKDIR /app
COPY requirements.txt ./
RUN python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt
# pytest: el agente valida su propio repo (proyecto memo-agente) con los tests antes de abrir un PR
COPY requirements-dev.txt ./
RUN /opt/venv/bin/pip install --no-cache-dir -r requirements-dev.txt
COPY src ./src
COPY prompts ./prompts
COPY config ./config

ENV PATH=/opt/venv/bin:$PATH PYTHONPATH=/app/src PYTHONUNBUFFERED=1 WORKDIR=/work CLAUDE_CONFIG_DIR=/home/node/.claude-cfg CLAUDE_CODE_DISABLE_AUTOUPDATE=1 DISABLE_TELEMETRY=1

# usuario sin privilegios (la imagen base ya trae 'node' con uid 1000)
RUN mkdir -p /work /ajustes /Volumes /home/node/.claude-cfg && chown node:node /work /ajustes /Volumes /home/node/.claude-cfg
USER node
# git/gh usan GITHUB_TOKEN del entorno (nunca queda escrito en disco)
RUN git config --global credential.helper '!f() { echo username=x-access-token; echo password=$GITHUB_TOKEN; }; f' \
 && git config --global user.name 'Claude (agente de Teo)' && git config --global user.email 'noreply@anthropic.com' \
 && git config --global url."https://github.com/".insteadOf git@github.com:
# commit con el que se construyo (lo pone `make`): sale en los reportes de bug
ARG VERSION=
ENV MEMO_VERSION=$VERSION
ENTRYPOINT ["tini", "--"]
CMD ["python", "-m", "agente"]
