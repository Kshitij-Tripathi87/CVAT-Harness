import io
from hashlib import sha256
from sentinel.core.deployment_policy import DataEgressPolicy
import wave

import httpx
import pytest
from fastapi.testclient import TestClient
from unittest.mock import Mock

from inspection.cube.jobs import InspectionJob, JobRegistry
from inspection.cube.voice import SarvamSpeech, SpeechProviderError
from inspection.cube.worker import app


def audio():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as clip:
        clip.setnchannels(1)
        clip.setsampwidth(2)
        clip.setframerate(16000)
        clip.writeframes((1000).to_bytes(2, "little", signed=True) * 3200)
    return buf.getvalue()


@pytest.mark.parametrize("language,detected", [("en-IN", "en-IN"), ("hi-IN", "hi-IN"), ("auto", "hi-IN")])
def test_sarvam_request_and_translated_transcript(language, detected):
    def respond(request):
        assert request.url.host == "api.sarvam.ai"
        assert request.headers["api-subscription-key"] == "secret"
        assert b'saaras:v4' in request.content and b'translate' in request.content
        assert (b'unknown' if language == "auto" else language.encode()) in request.content
        return httpx.Response(200, json={"transcript": "track the cube", "language_code": detected})

    service = SarvamSpeech("secret", 1, httpx.MockTransport(respond))
    assert service.transcribe(audio(), language) == {
        "transcript": "track the cube", "language": detected, "translated_to_english": True}
    with pytest.raises(SpeechProviderError, match="limit"):
        service.transcribe(audio(), language)


@pytest.mark.parametrize("status", [401, 402, 429, 500])
def test_provider_errors_do_not_leak_response_or_retry(status):
    handler = Mock(return_value=httpx.Response(status, text="sensitive response"))
    service = SarvamSpeech("secret", 2, httpx.MockTransport(handler))
    with pytest.raises(SpeechProviderError) as err:
        service.transcribe(audio(), "auto")
    assert "sensitive response" not in str(err.value)
    assert handler.call_count == 1


def test_voice_endpoint_requires_auth_and_explicit_cloud_selection():
    registry = JobRegistry([InspectionJob(2845121, 4840523, "cube", "track the cube", 0, 16, ".")])
    provider = Mock()
    provider.transcribe.return_value = {"transcript": "track the cube", "translated_to_english": True}
    runner = Mock()
    client = TestClient(app({}, registry, "x" * 32, runner, Mock(), provider, egress_policy=DataEgressPolicy("development_cloud", (("audio", sha256(audio()).hexdigest()),))))
    headers = {"Authorization": "Bearer " + "x" * 32, "X-Speech-Provider": "sarvam",
               "X-Speech-Language": "hi-IN"}
    assert client.post("/speech", content=audio()).status_code == 403
    assert client.post("/speech", headers=headers, content=audio()).json()["transcript"] == "track the cube"
    assert provider.transcribe.call_count == 1
    runner.submit.assert_not_called()
    assert client.post("/speech", headers=headers, content=b"invalid").status_code == 422
    assert provider.transcribe.call_count == 1


def test_translated_voice_requires_review_before_preview_dispatch():
    registry = JobRegistry([InspectionJob(2845121, 4840523, "cube", "track the cube", 0, 16, ".")])
    service = SarvamSpeech("secret", 1, httpx.MockTransport(lambda request: httpx.Response(
        200, json={"transcript": "track the selected cube", "language_code": "hi-IN"})))
    worker = Mock()
    worker.job.key = "2845121/4840523"
    runner = Mock()
    runner.submit.return_value = ("run-id", True)
    client = TestClient(app({"2845121/4840523": worker}, registry, "x" * 32, runner, Mock(), service, egress_policy=DataEgressPolicy("development_cloud", (("audio", sha256(audio()).hexdigest()),))))
    headers = {"Authorization": "Bearer " + "x" * 32, "X-Speech-Provider": "sarvam",
               "X-Speech-Language": "auto"}
    transcript = client.post("/speech", headers=headers, content=audio()).json()["transcript"]
    data = {"job": "2845121/4840523", "command": transcript,
            "seed": [302, 138, 410, 259], "frame": 0}
    plan = client.post("/command", headers=headers, json=data).json()
    assert plan["action"] == "track_preview"
    runner.submit.assert_not_called()
    data["image"] = "AA=="
    assert client.post("/run", headers=headers, json=data).status_code == 200
    runner.submit.assert_called_once()
    assert worker.step.call_args.args[-1] == "track the cube"

def test_production_cloud_audio_denied_even_with_provider():
    registry = JobRegistry([InspectionJob(2845121, 4840523, "cube", "track the cube", 0, 16, ".")])
    provider = Mock()
    client = TestClient(app({}, registry, "x"*32, Mock(), Mock(), provider,
                            egress_policy=DataEgressPolicy()))
    response = client.post("/speech", headers={"Authorization": "Bearer " + "x"*32,
                           "X-Speech-Provider": "sarvam"}, content=audio())
    assert response.status_code == 403
    provider.transcribe.assert_not_called()
