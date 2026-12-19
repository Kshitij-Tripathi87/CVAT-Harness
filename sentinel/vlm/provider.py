"""OpenAI-compatible local VLM client (Ollama, llama.cpp server, vLLM).

Hard rules:
- loopback endpoints only;
- JSON-object responses validated by a caller-supplied Pydantic schema;
- bounded retries at temperature 0 (deterministic as far as the server allows);
- the model is untrusted: its text is data, never an instruction to the
  harness and never a source of coordinates that skip validation.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

from pydantic import BaseModel


@dataclass(frozen=True)
class VlmConfig:
    endpoint: str = "http://127.0.0.1:11434/v1/chat/completions"
    model: str = "qwen3-vl:2b-instruct-q4_K_M"
    timeout_s: float = 60.0
    max_retries: int = 1
    temperature: float = 0.0

    def __post_init__(self):
        if not self.endpoint.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]")):
            raise ValueError("VLM endpoint must be loopback")
        if self.max_retries < 0:
            raise ValueError("max_retries must be >= 0")


class VlmError(RuntimeError):
    """The model failed, timed out or returned unparseable output."""


class LocalVlm:
    def __init__(self, config: VlmConfig | None = None):
        self.config = config or VlmConfig()

    def _post(self, payload: dict) -> dict:
        req = urllib.request.Request(
            self.config.endpoint,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=self.config.timeout_s) as resp:
            return json.loads(resp.read().decode())

    def complete_json(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        """Ask for one JSON object and validate it against ``schema``."""
        payload = {
            "model": self.config.model,
            "temperature": self.config.temperature,
            "stream": False,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        last: Exception | None = None
        for _attempt in range(self.config.max_retries + 1):
            try:
                body = self._post(payload)
                content = body["choices"][0]["message"]["content"]
                return schema.model_validate_json(content)
            except urllib.error.URLError as exc:
                last = exc  # endpoint down: retrying cannot help
                break
            except (KeyError, IndexError, json.JSONDecodeError, ValueError) as exc:
                last = exc  # malformed output: one retry at temperature 0
        raise VlmError(f"VLM failed after retries: {last}") from last

    def available(self) -> bool:
        try:
            base = self.config.endpoint.split("/v1/")[0]
            with urllib.request.urlopen(f"{base}/v1/models", timeout=2) as resp:
                return resp.status == 200
        except OSError:
            return False