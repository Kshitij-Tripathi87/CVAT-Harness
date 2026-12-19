"""AgentCore Runtime entry point; no CVAT credentials, network tools or mutation tools."""
from inspection.cube.agent_planner import BedrockPlanner, PlannerError, aws_client


def handle(payload, planner):
    if not isinstance(payload, dict) or set(payload) != {'command'}:
        raise PlannerError('Invalid request')
    return planner(payload['command'])


def main():
    from bedrock_agentcore.runtime import BedrockAgentCoreApp
    app = BedrockAgentCoreApp()
    planner = BedrockPlanner(aws_client('bedrock-runtime'))

    @app.entrypoint
    def invoke(payload):
        return handle(payload, planner)

    app.run()


if __name__ == '__main__':
    main()
