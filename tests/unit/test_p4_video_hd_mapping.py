"""Video detection generations compare geometry in a verified common frame."""

from __future__ import annotations

import pytest

from photo_search.catalog.errors import CatalogError
from photo_search.face.engine import FaceDocument
from photo_search.face.processor import artifact_ref, build_payload, validate_payload


def test_hd_face_document_has_distinct_artifact_identity_and_preserves_old_contract():
    document = FaceDocument((1280, 720), (1280, 720), 1.0, (), 1)
    old = build_payload(input_revision="a" * 64, location_id=1, document=document,
                        decode_format="JPEG", video_poster_time=2000)
    new = build_payload(input_revision="a" * 64, location_id=1, document=document,
                        decode_format="JPEG", video_poster_time=2000, video_hd=True)
    validate_payload(old)
    validate_payload(new)
    assert artifact_ref(old)["artifact_id"].endswith(":video-poster-1:2000")
    assert artifact_ref(new)["artifact_id"].endswith(":video-poster-2:2000")
    assert artifact_ref(old)["artifact_revision"] != artifact_ref(new)["artifact_revision"]
    with pytest.raises(CatalogError):
        validate_payload({**new, "poster_time_ms": "not a number"})


def test_video_hd_executor_dispatches_and_emits_v2_artifact(monkeypatch):
    from photo_search.face import contract, processor

    document = FaceDocument((1280, 720), (1280, 720), 1.0, (), 1)
    payload = build_payload(input_revision="b" * 64, location_id=1, document=document,
                            decode_format="JPEG", video_poster_time=2000, video_hd=True)
    monkeypatch.setattr(processor, "_published_video_poster_payload", lambda *a, **kw: None)
    called = []
    monkeypatch.setattr(processor, "extract_for_video_hd", lambda *a, **kw: called.append(kw) or payload)
    executor = processor.face_executor(object(), engine_cache=object(), wall_clock=lambda: 1)
    result = executor({"job_id": 1, "lease_token": "lease", "input_revision": "b" * 64,
                       "task_type": contract.FACE_VIDEO_HD_TASK_TYPE + "_2000", "processor_id": contract.FACE_PROCESSOR_ID,
                       "resolved_device": "cpu", "runtime_provider": "CPUExecutionProvider",
                       "precision": "FP32", "subject_id": "5"})
    assert result["state"] == "SUCCEEDED"
    assert called[0]["poster_time_ms"] == 2000
    assert result["artifacts"][0]["artifact_id"].endswith(":video-poster-2:2000")
