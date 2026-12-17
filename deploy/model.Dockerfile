FROM python:3.12.12-slim-bookworm
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY deploy/requirements.txt deploy/cvat-requirements.txt deploy/model-requirements.txt deploy/
RUN python -m pip install --no-cache-dir --only-binary=:all: -r deploy/model-requirements.txt && python -m pip check
COPY harness/*.py harness/
COPY gateway/*.py gateway/
COPY spikes/*.py spikes/
COPY eval/*.py eval/
COPY deploy/parts.sha256 deploy/
ARG VERSION=dev
ENV APP_VERSION=${VERSION}
LABEL org.opencontainers.image.version=${VERSION}
USER 10001:10001
ENTRYPOINT ["python","-m"]
CMD ["spikes.learned_sample","--help"]
