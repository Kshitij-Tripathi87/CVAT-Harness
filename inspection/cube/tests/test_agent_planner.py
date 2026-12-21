from hashlib import sha256
from sentinel.core.deployment_policy import DataEgressPolicy
import io
import json
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
from inspection.cube.agent_planner import (
    AgentCorePlanner, BedrockPlanner, CallBudget, PlannerError, configured_planner,
)
from inspection.cube.agentcore_runtime import handle
from inspection.cube.jobs import InspectionJob, JobRegistry
from inspection.cube.worker import app


def answer(intent):
    return {'stopReason': 'tool_use', 'output': {'message': {'content': [
        {'toolUse': {'name': 'choose_preview_intent', 'input': intent}}
    ]}}}


@pytest.mark.parametrize('text,intent', [
    ('पूरे वीडियो में इस घन को ट्रैक करो', 'track_preview'),
    ('cube ko end tak follow karo', 'track_preview'),
    ('track it', 'clarify_object'),
    ('track cube frames 5 to 9', 'clarify_range'),
    ('save annotations', 'unsupported'),
])
def test_bedrock_contract(text, intent):
    client = Mock()
    client.converse.return_value = answer({'intent': intent})
    assert BedrockPlanner(client)(text) == {'intent': intent}
    sent = json.loads(client.converse.call_args.kwargs['messages'][0]['content'][0]['text'])
    assert sent == {'command': text}
    assert client.converse.call_args.kwargs['inferenceConfig']['maxTokens'] == 128


@pytest.mark.parametrize('value', [
    {'intent': 'write'}, {'intent': 'track_preview', 'job': 'other'},
    {'intent': []}, {}, None,
])
def test_invalid_model_tool(value):
    client = Mock()
    client.converse.return_value = answer(value)
    with pytest.raises(PlannerError):
        BedrockPlanner(client)('hello')


def test_clarification_turn_is_bounded_and_validated():
    client = Mock()
    client.converse.return_value = answer({'intent': 'track_preview'})
    BedrockPlanner(client)('yes, the cube', 'clarify_object', 'yes')
    sent = json.loads(client.converse.call_args.kwargs['messages'][0]['content'][0]['text'])
    assert sent == {'command': 'yes, the cube', 'prior_question': 'clarify_object',
                    'prior_answer': 'yes'}
    # The answer is data: it can never introduce a new intent or bypass validation.
    for bad in [('yes', 'clarify_object', None), ('yes', 'track_preview', 'yes'),
                ('yes', 'clarify_object', '   '), ('yes', 'clarify_object', 'x' * 513)]:
        with pytest.raises(PlannerError):
            BedrockPlanner(client)(*bad)


def test_agentcore_payload_carries_the_clarification():
    client = Mock()
    client.invoke_agent_runtime.return_value = {'response': io.BytesIO(b'{"intent":"track_preview"}')}
    AgentCorePlanner(client, 'arn')('haan, wahi cube', 'clarify_object', 'haan')
    assert json.loads(client.invoke_agent_runtime.call_args.kwargs['payload']) == {
        'command': 'haan, wahi cube', 'prior_question': 'clarify_object', 'prior_answer': 'haan'}
    client.reset_mock()
    with pytest.raises(PlannerError):  # rejected before any network call
        AgentCorePlanner(client, 'arn')('yes', 'clarify_object', None)
    client.invoke_agent_runtime.assert_not_called()


def test_runtime_accepts_bounded_clarification_payload():
    seen = {}

    def planner(command, prior_question=None, prior_answer=None):
        seen.update(command=command, q=prior_question, a=prior_answer)
        return {'intent': 'track_preview'}

    assert handle({'command': 'yes', 'prior_question': 'clarify_object', 'prior_answer': 'haan'},
                  planner) == {'intent': 'track_preview'}
    assert seen == {'command': 'yes', 'q': 'clarify_object', 'a': 'haan'}
    with pytest.raises(PlannerError):
        handle({'command': 'yes', 'prior_question': 'write', 'prior_answer': 'yes'}, planner)


def test_remote_roundtrip():
    client = Mock()
    client.invoke_agent_runtime.return_value = {'response': io.BytesIO(b'{"intent":"clarify_range"}')}
    assert AgentCorePlanner(client, 'arn')('partial') == {'intent': 'clarify_range'}
    args = client.invoke_agent_runtime.call_args.kwargs
    assert len(args['runtimeSessionId']) >= 33
    assert json.loads(args['payload']) == {'command': 'partial'}
    assert handle({'command': 'partial'}, lambda _: {'intent': 'clarify_range'}) == {'intent': 'clarify_range'}
    with pytest.raises(PlannerError):
        handle({'command': 'partial', 'tool': 'write'}, Mock())


def test_budget_survives_restart(tmp_path):
    path = tmp_path / 'journal'
    CallBudget(path, 1).reserve()
    with pytest.raises(PlannerError):
        CallBudget(path, 1).reserve()


def test_opt_in(monkeypatch):
    monkeypatch.setenv('HARNESS_PLANNER', 'bedrock')
    monkeypatch.delenv('HARNESS_PUBLIC_TEXT_CONSENT', raising=False)
    with pytest.raises(ValueError):
        configured_planner(':memory:')


def test_api_clarify_confirm_and_canonical_path():
    registry = JobRegistry([InspectionJob(2845121, 4840523, 'cube', 'track the cube', 0, 16, '.')])
    planner = Mock(side_effect=[{'intent': 'clarify_object'}, {'intent': 'track_preview'}])
    runner = Mock()
    worker = Mock()
    worker.job = registry.jobs()[0]
    client = TestClient(app({'2845121/4840523': worker}, registry, 'x'*32, runner, Mock(), planner=planner, egress_policy=DataEgressPolicy("development_cloud", tuple(("text", sha256(t.encode()).hexdigest()) for t in ("track it", "cube ko end tak follow karo")))))
    headers = {'Authorization': 'Bearer ' + 'x'*32}
    data = {'job': '2845121/4840523', 'seed': [302,138,410,259], 'frame': 0, 'command': 'track it'}
    assert client.post('/command', json={**data, 'frame': 5}, headers=headers).status_code == 400
    assert client.post('/command', json={**data, 'job': '1/1'}, headers=headers).status_code == 400
    assert client.post('/command', json=data).status_code == 403
    planner.assert_not_called()
    assert client.post('/command', json=data, headers=headers).json()['action'] == 'clarify'
    data['command'] = 'cube ko end tak follow karo'
    plan = client.post('/command', json=data, headers=headers).json()
    assert plan['requires_confirmation'] and plan['command'] == 'track the cube'
    runner.submit.assert_not_called()
    assert client.post('/run', json={**data, 'image': 'eA=='}, headers=headers).status_code == 400
    runner.submit.return_value = ('run-id', True)
    assert client.post('/run', json={**data, 'command': plan['command'], 'image': 'eA=='}, headers=headers).status_code == 200
    runner.submit.assert_called_once()
    assert planner.call_count == 2
