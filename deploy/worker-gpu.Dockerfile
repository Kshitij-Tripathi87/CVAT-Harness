# GPU base must be approved for the target driver/CUDA and already present.
ARG CUDA_WORKER_BASE_IMAGE
FROM ${CUDA_WORKER_BASE_IMAGE}
ARG CUDA_WORKER_BASE_IMAGE
ARG WORKER_REQUIREMENTS_LOCK=release/worker-gpu.lock
ARG SAM3_WHEEL_PATH
ARG SAM3_WHEEL_SHA256
ARG SAM3_DEPENDENCIES_LOCK=release/sam3-dependencies.lock
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN printf '%s' "$CUDA_WORKER_BASE_IMAGE" | grep -Eq '@sha256:[a-f0-9]{64}$' && printf '%s' "$SAM3_WHEEL_SHA256" | grep -Eq '^[a-f0-9]{64}$'
COPY ${WORKER_REQUIREMENTS_LOCK} /tmp/worker.lock
COPY ${SAM3_DEPENDENCIES_LOCK} /tmp/sam3.lock
COPY release/wheelhouse/ /tmp/wheelhouse/
COPY ${SAM3_WHEEL_PATH} /tmp/wheel/
RUN set -eu; set -- /tmp/wheel/*.whl; test "$#" = 1; printf '%s  %s\n' "$SAM3_WHEEL_SHA256" "$1" | sha256sum -c -; python -m pip install --no-index --find-links=/tmp/wheelhouse --require-hashes --only-binary=:all: -r /tmp/worker.lock -r /tmp/sam3.lock; python -m pip install --no-index --no-deps "$1"; python -m pip check; rm -rf /tmp/wheelhouse /tmp/wheel /tmp/worker.lock /tmp/sam3.lock
COPY sentinel/ sentinel/
RUN mkdir -p /state && chown 10001:10001 /state
ENV PVH_LOCAL_STATE_DIR=/state
USER 10001:10001
ENTRYPOINT ["python", "-m", "sentinel.runtime.supervisor"]
CMD ["local"]
