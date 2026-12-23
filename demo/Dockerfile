# Build from the repository root: docker build -f demo/Dockerfile -t imap-mcp-demo .
FROM astral/uv:0.11 AS uv

# Ubuntu 24.04 carries Dovecot 2.3 and Python 3.12. Dovecot 2.4 needs a
# different config format.
FROM ubuntu:24.04
RUN apt-get update \
  && apt-get install -y --no-install-recommends ca-certificates dovecot-imapd openssl python3 \
  && rm -rf /var/lib/apt/lists/* \
  && useradd --system --home-dir /srv/demo --shell /usr/sbin/nologin demo

COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /srv/imap-mcp
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src src
RUN UV_PYTHON=/usr/bin/python3 uv sync --locked --no-dev --no-editable --no-cache

COPY demo /srv/demo
RUN chown demo:demo /srv/demo
USER demo
ENV PATH=/srv/imap-mcp/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    IMAP_MCP_ACCOUNTS=/srv/demo/accounts.demo.toml
EXPOSE 10000
CMD ["/srv/demo/start.sh"]
