"""Router decisions without network: failover order, skips, no silent fallback."""

import os
from hashlib import sha256
from sentinel.core.deployment_policy import DataEgressPolicy
from unittest import TestCase
from unittest.mock import patch

import httpx

from scripts import voice_router


class Router(TestCase):
    def test_skips_providers_without_keys_and_fails_over(self):
        env = {"SARVAM_API_KEY": "k1", "FISH_AUDIO_API_KEY": "k2"}
        calls = []

        def fake(provider, text, client):
            calls.append(provider)
            if provider == "sarvam":
                raise httpx.HTTPStatusError("402", request=httpx.Request("POST", "https://x"), response=httpx.Response(402))
            return b"audio"

        with patch.dict(os.environ, env), patch.object(voice_router, "synthesize", fake):
            provider, audio = voice_router.route("hello", egress_policy=DataEgressPolicy("development_cloud", (("text", sha256(b"hello").hexdigest()),)))
        self.assertEqual((provider, audio, calls), ("fish", b"audio", ["sarvam", "fish"]))

    def test_no_keys_is_an_explicit_error(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError) as ctx:
                voice_router.route("hello", egress_policy=DataEgressPolicy("development_cloud", (("text", sha256(b"hello").hexdigest()),)))
        self.assertIn("no provider configured", str(ctx.exception))

    def test_all_failed_reports_tried_providers(self):
        def fail(provider, text, client):
            raise httpx.ConnectError("down")

        with patch.dict(os.environ, {"SARVAM_API_KEY": "k", "ELEVENLABS_API_KEY": "k",
                                     "ELEVENLABS_VOICE_ID": "v"}), \
                patch.object(voice_router, "synthesize", fail):
            with self.assertRaises(RuntimeError) as ctx:
                voice_router.route("hello", egress_policy=DataEgressPolicy("development_cloud", (("text", sha256(b"hello").hexdigest()),)))
        self.assertIn("sarvam", str(ctx.exception))
    def test_production_never_calls_configured_provider(self):
        with patch.dict(os.environ, {"SARVAM_API_KEY": "k"}, clear=True), patch.object(voice_router, "synthesize") as call:
            with self.assertRaisesRegex(RuntimeError, "not approved"):
                voice_router.route("hello", egress_policy=DataEgressPolicy())
            call.assert_not_called()
