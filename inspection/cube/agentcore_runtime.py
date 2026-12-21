"""AgentCore Runtime entry point; no CVAT credentials, network tools or mutation tools."""
from inspection.cube.agent_planner import BedrockPlanner, PlannerError, aws_client, validate_turn


def handle(payload, planner):
    if not isinstance(payload, dict) or not set(payload) <= {'command', 'prior_question', 'prior_answer'}:
        raise PlannerError('Invalid request')
    turn = validate_turn(payload.get('command'), payload.get('prior_question'), payload.get('prior_answer'))
    if 'prior_question' in turn:
        return planner(turn['command'], turn['prior_question'], turn['prior_answer'])
    return planner(turn['command'])  # simple planners keep their one-argument contract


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
