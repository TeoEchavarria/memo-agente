FROM node:22-bookworm-slim

# Claude Code (misma version con la que se probo) + Python para el agente
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates tini git gh \
 && rm -rf /var/lib/apt/lists/* \
 && npm install -g @anthropic-ai/claude-code@2.1.326 \
 && npm cache clean --force

WORKDIR /app
COPY requirements.txt requirements-obs.txt ./
ARG OBS=0
RUN python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir -r $([ "$OBS" = "1" ] && echo requirements-obs.txt || echo requirements.txt)
COPY src ./src
COPY prompts ./prompts
COPY config ./config

ENV PATH=/opt/venv/bin:$PATH PYTHONPATH=/app/src PYTHONUNBUFFERED=1 WORKDIR=/work CLAUDE_CONFIG_DIR=/home/node/.claude-cfg CLAUDE_CODE_DISABLE_AUTOUPDATE=1 DISABLE_TELEMETRY=1

# usuario sin privilegios (la imagen base ya trae 'node' con uid 1000)
RUN mkdir -p /work /ajustes /home/node/.claude-cfg && chown node:node /work /ajustes /home/node/.claude-cfg
USER node
# git/gh usan GITHUB_TOKEN del entorno (nunca queda escrito en disco)
RUN git config --global credential.helper '!f() { echo username=x-access-token; echo password=$GITHUB_TOKEN; }; f' \
 && git config --global user.name 'Claude (agente de Teo)' && git config --global user.email 'noreply@anthropic.com' \
 && git config --global url."https://github.com/".insteadOf git@github.com:
ENTRYPOINT ["tini", "--"]
CMD ["python", "-m", "agente"]
