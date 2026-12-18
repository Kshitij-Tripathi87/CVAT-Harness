import pytest

from sentinel.core.factory import (
    ProjectPermissions,
    QualificationError,
    RecipeSpec,
    WorkerDefinition,
    qualify,
    replica_target,
)

REGISTRY = {
    "inspect": RecipeSpec("inspect", writes=False),
    "mask_preview": RecipeSpec("mask_preview", writes=False),
    "refine_selection": RecipeSpec("refine_selection", writes=True,
                                   retryable_errors=frozenset({"TimeoutError", "LowIoU"})),
}
VALIDATORS = frozenset({"geometry_ok", "mask_iou"})
PERMS = ProjectPermissions(allowed_recipes=frozenset({"inspect", "mask_preview", "refine_selection"}),
                           max_frames=200, max_objects=500, wall_seconds=600)


def definition(**kw):
    base = dict(worker_id="w1", recipe="inspect", model_profile="det",
                model_digests={"det": "a" * 64}, max_frames=100, max_objects=100,
                wall_seconds=60, validator="geometry_ok")
    return WorkerDefinition(**{**base, **kw})


def test_valid_definition_qualifies():
    qualify(definition(), registry=REGISTRY, permissions=PERMS, validators=VALIDATORS)


@pytest.mark.parametrize(
    "change, message",
    [
        ({"recipe": "delete_everything"}, "not registered"),
        ({"recipe": "refine_selection", "validator": "mask_iou"}, "forbids writes"),
        ({"validator": "made_up"}, "not registered"),
        ({"max_frames": 201}, "exceeds project limit"),
        ({"max_objects": 501}, "exceeds project limit"),
        ({"wall_seconds": 601}, "exceeds project limit"),
        ({"retryable_errors": ["LowIoU"]}, "not allowed"),  # inspect may only retry TimeoutError
        ({"model_digests": {}}, "not pinned by digest"),
    ],
)
def test_model_cannot_widen_its_own_scope(change, message):
    with pytest.raises(QualificationError, match=message):
        qualify(definition(**change), registry=REGISTRY, permissions=PERMS, validators=VALIDATORS)


def test_permitted_recipe_and_errors_pass():
    narrow = ProjectPermissions(allowed_recipes=frozenset({"refine_selection"}), max_frames=10,
                                max_objects=10, wall_seconds=10, allow_write=True)
    qualify(definition(recipe="refine_selection", retryable_errors=["LowIoU"],
                       max_frames=10, max_objects=10, wall_seconds=10),
            registry=REGISTRY, permissions=narrow, validators=VALIDATORS)
    with pytest.raises(QualificationError, match="not permitted"):
        qualify(definition(), registry=REGISTRY, permissions=narrow, validators=VALIDATORS)


def test_definition_is_content_addressed():
    assert definition().content_digest() == definition().content_digest()
    assert definition().content_digest() != definition(max_frames=99).content_digest()


# P2: canonical inputs produce the same digest regardless of key order -------
def test_canonical_input_digest_is_order_independent():
    import json

    from sentinel.core.schemas import digest

    a = json.dumps({"b": 1, "a": 2, "nested": {"z": 3, "y": [1, 2]}})
    b = json.dumps({"a": 2, "nested": {"y": [1, 2], "z": 3}, "b": 1})
    assert digest(json.loads(a)) == digest(json.loads(b))


# Supervisor replication ------------------------------------------------
def test_replicas_scale_up_on_queue_age_and_stay_bounded():
    d = replica_target(queued=1, queue_age_s=45, current=0, max_replicas=4)
    assert d.replicas == 1 and d.reason == "queue too old"
    d = replica_target(queued=8, queue_age_s=45, current=1, max_replicas=4, capacity_per_replica=2)
    assert d.replicas == 4  # needs 4 for the backlog, capped at the limit
    d = replica_target(queued=50, queue_age_s=99, current=3, max_replicas=3)
    assert d.replicas == 3


def test_replicas_have_hysteresis():
    assert replica_target(queued=1, queue_age_s=20, current=2, max_replicas=4).reason == "holding"
    assert replica_target(queued=1, queue_age_s=5, current=2, max_replicas=4).replicas == 1
    assert replica_target(queued=0, queue_age_s=99, current=3, max_replicas=4).replicas == 0


def test_replica_inputs_validated():
    with pytest.raises(ValueError):
        replica_target(queued=1, queue_age_s=1, current=0, max_replicas=2, capacity_per_replica=0)
    with pytest.raises(ValueError):
        replica_target(queued=1, queue_age_s=1, current=0, max_replicas=-1)