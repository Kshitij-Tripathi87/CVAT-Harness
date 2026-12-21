"""Minimal TTS router: try providers in order, skip ones without a key.

A provider is skipped when its key is missing, and the next is tried when a
call fails (auth, rate limit, credits, network). No silent fallback: the
chosen provider is always printed, and a failure of all providers returns the
last error instead of fake audio.
"""

import os
import sys

import httpx
from sentinel.core.deployment_policy import DataEgressPolicy

PROVIDERS = {
    "sarvam": ("SARVAM_API_KEY", "https://api.sarvam.ai/text-to-speech"),
    "fish": ("FISH_AUDIO_API_KEY", "https://api.fish.audio/v1/tts"),
    "elevenlabs": ("ELEVENLABS_API_KEY", "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"),
}


def synthesize(provider: str, text: str, client: httpx.Client) -> bytes:
    key_env, url = PROVIDERS[provider]
    key = os.environ.get(key_env, "")
    if provider == "sarvam":
        response = client.post(url, headers={"api-subscription-key": key},
                               json={"text": text, "target_language_code": "en-IN",
                                     "speaker": "anushka"})
    elif provider == "fish":
        response = client.post(url, headers={"Authorization": f"Bearer {key}"},
                               json={"text": text, "format": "mp3"})
    else:
        voice = os.environ.get("ELEVENLABS_VOICE_ID", "")
        if not voice:
            raise RuntimeError("ELEVENLABS_VOICE_ID is not set")
        response = client.post(url.format(voice_id=voice),
                               headers={"xi-api-key": key},
                               json={"text": text, "model_id": "eleven_multilingual_v2"})
    response.raise_for_status()
    return response.content


def route(text: str, order=("sarvam", "fish", "elevenlabs"), client=None, *, egress_policy=None) -> tuple[str, bytes]:
    """Explicitly authorized development-only provider routing; never ambient proxy routing."""
    configured = [provider for provider in order if os.environ.get(PROVIDERS[provider][0])]
    if not configured:
        raise RuntimeError("no provider configured: set at least one API key in .env")
    policy = egress_policy or DataEgressPolicy.from_env()
    if not policy.allows_external("text", text.encode("utf-8")):
        raise RuntimeError("cloud text not approved for this payload and deployment")
    own_client = client is None
    client = client or httpx.Client(timeout=30, trust_env=False, follow_redirects=False)
    tried, last_error = [], None
    try:
        for provider in configured:
            tried.append(provider)
            try:
                return provider, synthesize(provider, text, client)
            except (httpx.HTTPError, RuntimeError) as exc:
                last_error = exc
                print(f"{provider} failed ({type(exc).__name__}); trying next", file=sys.stderr)
    finally:
        if own_client:
            client.close()
    raise RuntimeError(f"all providers failed after trying {tried}") from last_error


if __name__ == "__main__":
    provider, audio = route("The boundary refinement is ready for review.")
    out = f"reply-{provider}.mp3"
    with open(out, "wb") as fh:
        fh.write(audio)
    print(f"wrote {out} ({len(audio)} bytes) from {provider}")