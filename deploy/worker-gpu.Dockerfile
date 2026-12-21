# GPU worker. The base image is supplied by the model-release pipeline and must be
# pinned by OCI digest to a tested PyTorch/CUDA/NVIDIA runtime. SAM3 code and dependencies
# are provided as separately hashed build artifacts; model weights are never baked in.
ARG CUDA_WORKER_BASE_IMAGE
FROM ${CUDA_WORKER_BASE_IMAGE}

ARG SAM3_WHEEL_PATH
ARG SAM3_WHEEL_SHA256
ARG SAM3_DEPENDENCIES_LOCK
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY deploy/worker-common-requirements.txt /tmp/worker-requirements.txt
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r /tmp/worker-requirements.txt

# The wheel and hash-locked dependency file are built from an approved immutable
# facebookresearch/sam3 source commit in the release pipeline; do not download them
# at runtime or commit them to this repository.
RUN test -n "${SAM3_WHEEL_PATH}" && test -n "${SAM3_WHEEL_SHA256}" \
    && test -n "${SAM3_DEPENDENCIES_LOCK}"
COPY ${SAM3_WHEEL_PATH} /tmp/sam3.whl
COPY ${SAM3_DEPENDENCIES_LOCK} /tmp/sam3-dependencies.lock
RUN echo "${SAM3_WHEEL_SHA256}  /tmp/sam3.whl" | sha256sum -c - \
    && python -m pip install --no-cache-dir --require-hashes -r /tmp/sam3-dependencies.lock \
    && python -m pip install --no-cache-dir --no-deps /tmp/sam3.whl

COPY sentinel /app/sentinel
ENTRYPOINT ["python", "-m", "sentinel.runtime.aws.worker_entrypoint"]
