# Single-process CPU worker. Build the final release from a digest-pinned Python base
# and a generated, hash-locked requirements file.
ARG PYTHON_BASE_IMAGE=python:3.12-slim
FROM ${PYTHON_BASE_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY deploy/worker-common-requirements.txt /tmp/worker-requirements.txt
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r /tmp/worker-requirements.txt
COPY sentinel /app/sentinel

ENTRYPOINT ["python", "-m", "sentinel.runtime.aws.worker_entrypoint"]
