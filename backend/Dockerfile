# Backend image (API + worker + migrations). Python env managed by conda (micromamba),
# from the same environment.yml developers use. Runs as the non-root `mambauser`.
FROM mambaorg/micromamba:1.5.10

WORKDIR /app
COPY --chown=$MAMBA_USER:$MAMBA_USER environment.yml /tmp/environment.yml
RUN micromamba install -y -n base -f /tmp/environment.yml \
    && micromamba clean --all --yes

COPY --chown=$MAMBA_USER:$MAMBA_USER alembic.ini pyproject.toml ./
COPY --chown=$MAMBA_USER:$MAMBA_USER alembic ./alembic
COPY --chown=$MAMBA_USER:$MAMBA_USER app ./app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    PATH=/opt/conda/bin:$PATH \
    WORKER_HEARTBEAT_FILE=/tmp/worker-alive

USER $MAMBA_USER
EXPOSE 8000
# micromamba's entrypoint activates the env before running CMD.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
