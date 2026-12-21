"""OpenAI-compatible local VLM client (Ollama, llama.cpp server, vLLM).

Hard rules:
- exact loopback or administrator-approved internal HTTPS endpoints;
- no redirects or ambient proxy routing; remote model identity must be pinned;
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
from urllib.parse import urlsplit
import re
import ssl

from pydantic import BaseModel


@dataclass(frozen=True)
class VlmConfig:
    endpoint: str = "http://127.0.0.1:11434/v1/chat/completions"
    model: str = "qwen3-vl:2b-instruct-q4_K_M"
    timeout_s: float = 60.0
    max_retries: int = 1
    temperature: float = 0.0
    approved_internal_endpoints: tuple[str, ...] = ()
    expected_model_sha256: str | None = None
    ca_file: str | None = None

    def __post_init__(self):
        parsed = urlsplit(self.endpoint)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment or parsed.path != "/v1/chat/completions"
                or any(c.isspace() for c in self.endpoint)):
            raise ValueError("invalid model endpoint")
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError("invalid model endpoint port")
        if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            if parsed.scheme != "https" or self.endpoint not in self.approved_internal_endpoints:
                raise ValueError("model endpoint must be loopback or explicitly approved internal HTTPS")
            if not self.expected_model_sha256 or not re.fullmatch("[a-f0-9]{64}", self.expected_model_sha256):
                raise ValueError("approved remote model digest is required")
        if not self.model.strip() or not 0 < self.timeout_s <= 300 or not 0 <= self.max_retries <= 3:
            raise ValueError("invalid model runtime budget")

    @property
    def is_remote(self):
        return urlsplit(self.endpoint).hostname not in ("127.0.0.1", "localhost", "::1")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.URLError("model redirects are prohibited")



class VlmError(RuntimeError):
    """The model failed, timed out or returned unparseable output."""


class LocalVlm:
    def __init__(self, config: VlmConfig | None = None):
        self.config = config or VlmConfig()
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect(),
            urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=self.config.ca_file)),
        )

    def _open(self, req, timeout):
        return self._opener.open(req, timeout=timeout)

    def _post(self, payload: dict) -> dict:
        req = urllib.request.Request(
            self.config.endpoint,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with self._open(req, timeout=self.config.timeout_s) as resp:
            return json.loads(resp.read().decode())

    def complete_json(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        """Ask for one JSON object and validate it against ``schema``."""
        if self.config.is_remote and not self.available():
            raise VlmError("approved remote model identity unavailable")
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
            base = self.config.endpoint.rsplit("/v1/", 1)[0]
            with self._open(f"{base}/v1/models", timeout=2) as resp:
                data = json.loads(resp.read())
            return any(
                row.get("id") == self.config.model
                and (self.config.expected_model_sha256 is None
                     or row.get("sha256") == self.config.expected_model_sha256)
                for row in data["data"]
            )
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return False
