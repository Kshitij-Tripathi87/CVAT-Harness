# Offline build: base image must already be available in the authorized OCI store.
ARG PYTHON_BASE_IMAGE
FROM ${PYTHON_BASE_IMAGE}
ARG PYTHON_BASE_IMAGE
ARG WORKER_REQUIREMENTS_LOCK=release/worker-cpu.lock
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN printf '%s' "$PYTHON_BASE_IMAGE" | grep -Eq '@sha256:[a-f0-9]{64}$'
COPY ${WORKER_REQUIREMENTS_LOCK} /tmp/worker.lock
COPY release/wheelhouse/ /tmp/wheelhouse/
RUN python -m pip install --no-index --find-links=/tmp/wheelhouse --require-hashes --only-binary=:all: -r /tmp/worker.lock && python -m pip check && rm -rf /tmp/wheelhouse /tmp/worker.lock
COPY sentinel/ sentinel/
RUN mkdir -p /state && chown 10001:10001 /state
ENV PVH_LOCAL_STATE_DIR=/state
USER 10001:10001
ENTRYPOINT ["python", "-m", "sentinel.runtime.supervisor"]
CMD ["local"]
