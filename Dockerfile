FROM python:3.12-slim AS builder
WORKDIR /src
COPY . .
RUN python -m venv /opt/venv && /opt/venv/bin/python -m pip install --no-cache-dir .

FROM python:3.12-slim AS runtime-base
RUN groupadd -g 10001 cog && useradd -u 10001 -g 10001 -m -d /home/cog cog \
    && install -d -m 0700 -o 10001 -g 10001 /home/cog/.memery
ENV HOME=/home/cog PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /home/cog

# Core has no third-party Python runtime packages and never starts MCP.
FROM runtime-base AS core
COPY . /opt/cogcontinuum
USER 10001:10001
ENTRYPOINT ["python", "-I", "-S", "/opt/cogcontinuum/run_server.py", "--core"]
CMD ["node-check"]

# Optional transport edition; independent of the full vector/MCP stack.
FROM python:3.12-slim AS federation-builder
WORKDIR /src
COPY . .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/python -m pip install --no-cache-dir --no-deps . \
    && /opt/venv/bin/python -m pip install --no-cache-dir ./extensions/federation

FROM runtime-base AS federation
COPY --from=federation-builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
USER 10001:10001
ENTRYPOINT ["cogcontinuum-federation"]
CMD ["--help"]

# Default target: retain the existing full MCP installation and entrypoint.
FROM runtime-base AS full
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
USER 10001:10001
ENTRYPOINT ["memery"]
CMD ["--stdio"]
