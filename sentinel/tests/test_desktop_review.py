import pytest

from sentinel.core.confirmation import ReviewError
from sentinel.tests.test_writeback import env, item  # noqa: F401
from sentinel.ui import desktop_review


@pytest.mark.parametrize("fault", ["cancel", "digest", "challenge", None])
def test_desktop_review_dispatches_only_complete_input(env, monkeypatch, fault):  # noqa: F811
    _, ledger, service, task = env
    proposal = item()
    ledger.stage(service.session_id, proposal)
    review = service.prepare_create([proposal])

    def dialog(request):
        assert review.revision in request["details"]
        if fault == "cancel":
            raise ReviewError("cancelled")
        return {"digest": "changed" if fault == "digest" else request["digest"],
                "transcript": "no" if fault == "challenge" else "confirm " + request["challenge"]}

    monkeypatch.setattr(desktop_review, "_show_native", dialog)
    if fault:
        with pytest.raises(ReviewError):
            desktop_review.review_on_desktop(service, review.review_id)
        assert not task.shapes
        assert service.journal.inspect(service.scope, service.session_id, service.principal, review.review_id)["state"] == "invalid"
    else:
        assert desktop_review.review_on_desktop(service, review.review_id).reconciled
        review = service.prepare_undo([proposal["object_id"]])
        assert not desktop_review.review_on_desktop(service, review.review_id).unresolved
        assert not task.shapes
