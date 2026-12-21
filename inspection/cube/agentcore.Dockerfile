# Build using --platform linux/arm64 from the repository root.
FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir boto3 bedrock-agentcore
COPY inspection/cube/agent_planner.py inspection/cube/agentcore_runtime.py /app/inspection/cube/
RUN useradd -m -u 10001 runtime
USER 10001
EXPOSE 8080
CMD ["python", "-m", "inspection.cube.agentcore_runtime"]
