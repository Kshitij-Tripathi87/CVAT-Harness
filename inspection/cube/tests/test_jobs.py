import json

import pytest

from inspection.cube.jobs import InspectionJob, JobRegistry


def entry(**kw):
    base = dict(task_id=1, job_id=2, label="part", command="track it",
                frame_start=0, frame_end=10, data_dir="frames")
    return {**base, **kw}


def test_load_and_lookup(tmp_path):
    path = tmp_path / "jobs.json"
    path.write_text(json.dumps([entry(), entry(job_id=3)]))
    reg = JobRegistry.load(path)
    assert reg.get(1, 2).key == "1/2"
    assert reg.get(1, 3).key == "1/3"
    assert reg.get(9, 9) is None  # unlisted: denied
    assert reg.commands() == {"track it"}


def test_duplicates_rejected(tmp_path):
    path = tmp_path / "jobs.json"
    path.write_text(json.dumps([entry(), entry()]))
    with pytest.raises(ValueError, match="duplicate"):
        JobRegistry.load(path)


@pytest.mark.parametrize("change", [
    {"frame_end": 0}, {"frame_start": -1}, {"task_id": 0}, {"label": ""},
    {"command": ""}, {"sneaky": True}, {"frame_end": 5, "frame_start": 5},
])
def test_invalid_entries_rejected(change):
    with pytest.raises((ValueError, KeyError)):
        InspectionJob.from_dict(entry(**change))


def test_frame_range_is_half_open():
    job = InspectionJob.from_dict(entry(frame_start=5, frame_end=8))
    assert [i for i in range(10) if job.covers(i)] == [5, 6, 7]


def test_empty_or_non_list_file_rejected(tmp_path):
    path = tmp_path / "jobs.json"
    for bad in ("[]", "{}", "[1]"):
        path.write_text(bad)
        with pytest.raises(ValueError):
            JobRegistry.load(path)