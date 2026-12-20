from hashlib import sha256
import pytest
from sentinel.core.deployment_policy import DataEgressPolicy


@pytest.mark.parametrize("profile", ["production_onprem", "disconnected_desktop"])
def test_no_egress_in_non_cloud_profiles_even_if_approved(profile):
    assert not DataEgressPolicy(profile, (("audio", sha256(b"public").hexdigest()),)).allows_external("audio", b"public")


def test_exact_kind_and_bytes_required():
    p = DataEgressPolicy("development_cloud", (("text", sha256(b"public").hexdigest()),))
    assert p.allows_external("text", b"public")
    assert not p.allows_external("text", b"public!")
    assert not p.allows_external("audio", b"public")


def test_default_and_malformed_policy():
    assert DataEgressPolicy.from_env({}).profile == "production_onprem"
    with pytest.raises(ValueError):
        DataEgressPolicy.from_env({"HARNESS_APPROVED_CLOUD_PAYLOADS": '{"text":["bad"]}'})
