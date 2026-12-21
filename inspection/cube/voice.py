"""Optional bounded Sarvam speech recognition for the cube preview."""

import io
import json
import threading
import wave


class SpeechProviderError(RuntimeError):
    pass


def validate_audio(raw):
    if not isinstance(raw, bytes) or not 44 <= len(raw) <= 320100:
        raise ValueError("Invalid command audio")
    try:
        with wave.open(io.BytesIO(raw), "rb") as clip:
            if (clip.getnchannels(), clip.getsampwidth(), clip.getframerate(),
                    clip.getcomptype()) != (1, 2, 16000, "NONE"):
                raise ValueError("Expected mono 16 kHz PCM WAV")
            count = clip.getnframes()
            if not 1600 <= count <= 160000 or len(clip.readframes(count)) != count * 2:
                raise ValueError("Invalid or truncated command audio")
    except (wave.Error, EOFError):
        raise ValueError("Invalid command audio") from None


class SarvamSpeech:
    """One cloud request per utterance; keys and raw audio are never logged."""

    def __init__(self, key, max_calls, transport=None):
        if not key or any(char.isspace() for char in key):
            raise ValueError("Missing or invalid Sarvam key")
        if not 1 <= max_calls <= 100:
            raise ValueError("Sarvam call limit must be between 1 and 100")
        self._key = key
        self._remaining = max_calls
        self._lock = threading.Lock()
        self._transport = transport

    def transcribe(self, audio, language):
        import httpx

        validate_audio(audio)
        if language not in ("auto", "en-IN", "hi-IN"):
            raise ValueError("Unsupported language")
        with self._lock:
            if self._remaining == 0:
                raise SpeechProviderError("Cloud speech call limit reached")
            self._remaining -= 1
        try:
            with httpx.Client(timeout=20, follow_redirects=False, trust_env=False,
                              transport=self._transport) as client:
                with client.stream(
                    "POST", "https://api.sarvam.ai/speech-to-text",
                    headers={"api-subscription-key": self._key},
                    files={"file": ("command.wav", audio, "audio/wav")},
                    data={"model": "saaras:v4", "mode": "translate",
                          "language_code": "unknown" if language == "auto" else language},
                ) as response:
                    if response.status_code != 200:
                        raise SpeechProviderError(f"Speech service returned HTTP {response.status_code}")
                    result = bytearray()
                    for chunk in response.iter_bytes():
                        if len(result) + len(chunk) > 65536:
                            raise SpeechProviderError("Speech service response too large")
                        result.extend(chunk)
            payload = json.loads(result)
            text = payload.get("transcript")
            detected = payload.get("language_code")
            if not isinstance(text, str) or not text.strip() or len(text) > 512:
                raise SpeechProviderError("Speech service returned an invalid transcript")
            if detected is not None and (not isinstance(detected, str) or len(detected) > 24):
                raise SpeechProviderError("Speech service returned an invalid language")
            return {"transcript": text.strip(), "language": detected,
                    "translated_to_english": True}
        except httpx.TransportError:
            raise SpeechProviderError("Speech service unavailable") from None
        except (ValueError, AttributeError):
            raise SpeechProviderError("Speech service returned invalid JSON") from None
