import pytest

from sentinel.core.policy import Budgets, CommitGate, Envelope, KillSwitch


def test_commit_gate_requires_explicit_approval():
    gate = CommitGate()
    assert not gate.check("batch-1")
    with pytest.raises(ValueError, match="dual confirmation"):
        gate.approve("batch-1")
    assert not gate.check("batch-1")


def test_local_ceiling_is_level_1():
    env = Envelope()
    assert env.max_level == 1
    assert env.allows(1, 3, "person", 0)
    assert not env.allows(2, 3, "person", 0)  # needs a grant


def test_scoped_auto_needs_grant_and_task():
    env = Envelope(max_level=2, grant_id="g1", task_ids=frozenset({3}), allowed_labels=frozenset({"person"}), max_objects=5)
    assert not env.allows(2, 3, "person", 4)
    assert not env.allows(2, 3, "person", 5)   # object budget
    assert not env.allows(2, 4, "person", 0)   # task outside scope
    assert not env.allows(2, 3, "vessel", 0)   # label outside scope
    assert not Envelope(max_level=2).allows(2, 3, "person", 0)  # no grant


def test_budgets_stop_on_exhaustion():
    b = Budgets(frames_per_run=2, objects_per_run=10)
    b.spend(frames=1)
    b.spend(frames=1)          # exactly fills the budget: allowed
    assert b.exhausted()       # and now no further spend is possible
    with pytest.raises(RuntimeError):
        b.spend(frames=1)
    assert b.used()["frames"] == 2  # failed spend consumed nothing
    with pytest.raises(RuntimeError):
        b.spend(objects=1)
    with pytest.raises(ValueError):
        b.spend(gold=1)


def test_kill_switch():
    k = KillSwitch()
    k.require_clear()
    k.trip("double-esc")
    k.trip("voice stop")
    assert k.tripped and k.reason == "double-esc"
    with pytest.raises(RuntimeError):
        k.require_clear()