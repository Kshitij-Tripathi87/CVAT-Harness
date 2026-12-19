import pytest

from inspection.cube.jobs import InspectionJob, JobRegistry
from inspection.cube.worker import command_plan


@pytest.fixture
def registry():
    return JobRegistry([InspectionJob(2845121, 4840523, "cube", "track the cube", 0, 16, ".")])


def test_finalized_command_produces_read_only_plan(registry):
    data = {"job": "2845121/4840523", "command": "Track the cube.",
            "seed": [302, 138, 410, 259], "frame": 0}
    assert command_plan(data, registry) == {
        "action": "track_preview", "job": data["job"], "seed": data["seed"],
        "frame_start": 0, "frame_end": 15, "command": "track the cube",
    }


def test_missing_selection_asks_operator(registry):
    result = command_plan({"job": "2845121/4840523", "command": "track the cube"}, registry)
    assert result["action"] == "ask_for_box"


@pytest.mark.parametrize("command", ["Track this cube.", "Track the selected cube",
                                     "Track the cube to the end"])
def test_safe_paraphrases_preserve_canonical_operation(registry, command):
    data = {"job": "2845121/4840523", "command": command,
            "seed": [302, 138, 410, 259], "frame": 0}
    assert command_plan(data, registry)["command"] == "track the cube"


@pytest.mark.parametrize("updates", [
    {"job": "2845121/4840524"}, {"command": ""}, {"command": "save the annotations"},
    {"seed": [True, 0, 20, 20]}, {"seed": [10, 10, 10, 20]}, {"frame": 1},
])
def test_invalid_commands_never_create_a_plan(registry, updates):
    data = {"job": "2845121/4840523", "command": "track the cube",
            "seed": [302, 138, 410, 259], "frame": 0}
    data.update(updates)
    with pytest.raises(ValueError):
        command_plan(data, registry)


def test_command_api_requires_token_and_never_dispatches(registry):
    from unittest.mock import Mock
    from fastapi.testclient import TestClient
    from inspection.cube.worker import app

    runner = Mock()
    client = TestClient(app({}, registry, "x" * 32, runner, Mock()))
    body = {"job": "2845121/4840523", "command": "track the cube",
            "seed": [302, 138, 410, 259], "frame": 0}
    assert client.post("/command", json=body).status_code == 403
    headers = {"Authorization": "Bearer " + "x" * 32}
    assert client.post("/command", json=body, headers=headers).json()["action"] == "track_preview"
    body["command"] = "save the annotations"
    assert client.post("/command", json=body, headers=headers).status_code == 400
    runner.submit.assert_not_called()
