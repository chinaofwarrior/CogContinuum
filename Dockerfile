FROM python:3.12-slim AS builder
WORKDIR /src
COPY . .
RUN python -m venv /opt/venv && /opt/venv/bin/python -m pip install --no-cache-dir .

FROM python:3.12-slim
RUN groupadd -g 10001 cog && useradd -u 10001 -g 10001 -m -d /home/cog cog \
    && install -d -m 0700 -o 10001 -g 10001 /home/cog/.memery
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" HOME=/home/cog PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /home/cog
USER 10001:10001
ENTRYPOINT ["memery"]
CMD ["--stdio"]
