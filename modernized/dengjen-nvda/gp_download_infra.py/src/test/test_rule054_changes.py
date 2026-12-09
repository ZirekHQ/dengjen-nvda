"""Approved changes (intended_change); they fail against the legacy module.

(A) RULE-054: a 206 whose Content-Range start differs from resume_offset is rejected.
(B) SEC-010: stream_to_file accepts max_bytes and refuses an oversized body.
"""

import hashlib

import pytest
from support import FakeResponse

OLD = bytes(range(256)) * 20  # 5120 bytes on disk
NEW = bytes(reversed(range(256))) * 20  # 5120 bytes of body

pytestmark = pytest.mark.intended_change


def stream(di, response, target, total=0, hasher=None, offset=0, **kwargs):
    di.stream_to_file(
        response, str(target), total, lambda p: None, hasher, offset, **kwargs
    )


def partial_target(tmp_path):
    target = tmp_path / "f.part"
    target.write_bytes(OLD)
    return target


@pytest.mark.parametrize(
    "content_range",
    [
        "bytes 0-5119/5120",
        "bytes 4000-9999/10240",
        "bytes 5121-10240/10241",
        None,
        "",
        "garbage",
        "bytes */10240",
        "bytes -5-10/20",
    ],
)
def test_rule054_resume_206_with_wrong_or_missing_content_range_raises_and_keeps_partial(
    di, tmp_path, content_range
):
    target = partial_target(tmp_path)
    headers = {} if content_range is None else {"Content-Range": content_range}
    response = FakeResponse(206, headers, NEW)
    with pytest.raises(RuntimeError):
        stream(di, response, target, 10240, hashlib.sha256(), len(OLD))
    assert target.read_bytes() == OLD


def test_rule054_sec010_max_bytes_exceeded_deletes_partial_and_raises(di, tmp_path):
    target = tmp_path / "f"
    with pytest.raises(RuntimeError):
        stream(di, FakeResponse(200, {}, bytes(10000)), target, 0, max_bytes=9999)
    assert not target.exists()


def test_rule054_sec010_max_bytes_stops_reading_early(di, tmp_path):
    response = FakeResponse(200, {}, bytes(100000))
    with pytest.raises(RuntimeError):
        stream(di, response, tmp_path / "f", 0, max_bytes=5000)
    assert response.consumed < 100000


def test_rule054_sec010_exactly_max_bytes_is_accepted(di, tmp_path):
    target = tmp_path / "f"
    stream(di, FakeResponse(200, {}, bytes(10000)), target, 0, max_bytes=10000)
    assert target.stat().st_size == 10000


def test_rule054_sec010_max_bytes_none_means_no_limit(di, tmp_path):
    target = tmp_path / "f"
    stream(di, FakeResponse(200, {}, bytes(50000)), target, 0, max_bytes=None)
    assert target.stat().st_size == 50000


def test_rule054_sec010_max_bytes_counts_resumed_bytes(di, tmp_path):
    target = partial_target(tmp_path)
    response = FakeResponse(206, {"Content-Range": "bytes 5120-10239/10240"}, NEW)
    with pytest.raises(RuntimeError):
        stream(di, response, target, 10240, None, len(OLD), max_bytes=10239)
    assert not target.exists()


def test_rule054_sec010_resumed_total_exactly_max_bytes_is_accepted(di, tmp_path):
    target = partial_target(tmp_path)
    response = FakeResponse(206, {"Content-Range": "bytes 5120-10239/10240"}, NEW)
    stream(di, response, target, 10240, None, len(OLD), max_bytes=10240)
    assert target.read_bytes() == OLD + NEW


def test_rule054_sec010_limit_counts_only_new_body_when_server_ignores_range(
    di, tmp_path
):
    target = partial_target(tmp_path)
    stream(
        di,
        FakeResponse(200, {}, NEW),
        target,
        len(NEW),
        None,
        len(OLD),
        max_bytes=len(NEW),
    )
    assert target.read_bytes() == NEW
