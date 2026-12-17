FROM python:3.12.12-slim-bookworm
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY deploy/requirements.txt .
RUN python -m pip install --no-cache-dir --only-binary=:all: --no-deps -r requirements.txt && python -m pip check
COPY harness/*.py harness/
COPY gateway/*.py gateway/
COPY spikes/*.py spikes/
COPY eval/*.py eval/
COPY profiles/synthetic.example.json profiles/
COPY tests/sequence.json tests/
ARG VERSION=dev
ENV APP_VERSION=${VERSION}
LABEL org.opencontainers.image.version=${VERSION}
USER 10001:10001
CMD ["python","-m","uvicorn","harness.api:app","--host","0.0.0.0","--port","8000","--no-access-log","--no-proxy-headers"]
