"""RULE-054 (P1): resumable partial downloads and disk streaming (legacy behaviour to keep)."""

import hashlib

import pytest
from support import FakeResponse

OLD = bytes(range(256)) * 20  # 5120 bytes already on disk
NEW = bytes(reversed(range(256))) * 20  # 5120 bytes of body
WHOLE = OLD + NEW


def partial_response(offset, body=NEW, total=None):
    total = offset + len(body) if total is None else total
    last = offset + len(body) - 1
    return FakeResponse(206, {"Content-Range": f"bytes {offset}-{last}/{total}"}, body)


def test_rule054_chunk_size_is_4096(di):
    assert di.DOWNLOAD_CHUNK_SIZE == 4096


def test_rule054_partial_size_missing_file_is_zero(di, tmp_path):
    assert di.resumable_partial_size(str(tmp_path / "nope.onnx"), 100) == 0


@pytest.mark.parametrize(
    "existing, expected, result",
    [
        (50, 100, 50),
        (99, 100, 99),
        (100, 100, 0),
        (150, 100, 0),
        (50, 0, 50),
        (50, None, 50),
        (0, 100, 0),
        (150, 0, 150),
    ],
)
def test_rule054_partial_size_rules(di, tmp_path, existing, expected, result):
    target = tmp_path / "f.part"
    target.write_bytes(b"x" * existing)
    assert di.resumable_partial_size(str(target), expected) == result


def test_rule054_206_with_offset_appends_and_hashes_whole_file(di, tmp_path):
    target = tmp_path / "f.part"
    target.write_bytes(OLD)
    hasher = hashlib.sha256()
    di.stream_to_file(
        partial_response(len(OLD)),
        str(target),
        len(WHOLE),
        lambda p: None,
        hasher,
        len(OLD),
    )
    assert target.read_bytes() == WHOLE
    assert hasher.hexdigest() == hashlib.sha256(WHOLE).hexdigest()


@pytest.mark.parametrize(
    "content_range", ["bytes 5120-10239/10240", "bytes 5120-10239/*"]
)
def test_rule054_206_whose_content_range_start_equals_offset_appends(
    di, tmp_path, content_range
):
    target = tmp_path / "f.part"
    target.write_bytes(OLD)
    hasher = hashlib.sha256()
    response = FakeResponse(206, {"Content-Range": content_range}, NEW)
    di.stream_to_file(response, str(target), 10240, lambda p: None, hasher, len(OLD))
    assert target.read_bytes() == WHOLE
    assert hasher.hexdigest() == hashlib.sha256(WHOLE).hexdigest()


def test_rule054_206_with_offset_and_no_hasher_appends(di, tmp_path):
    target = tmp_path / "f.part"
    target.write_bytes(OLD)
    di.stream_to_file(
        partial_response(len(OLD)),
        str(target),
        len(WHOLE),
        lambda p: None,
        None,
        len(OLD),
    )
    assert target.read_bytes() == WHOLE


def test_rule054_200_despite_resume_offset_overwrites_from_byte_zero(di, tmp_path):
    target = tmp_path / "f.part"
    target.write_bytes(OLD)
    hasher = hashlib.sha256()
    response = FakeResponse(200, {}, WHOLE)
    di.stream_to_file(
        response, str(target), len(WHOLE), lambda p: None, hasher, len(OLD)
    )
    assert target.read_bytes() == WHOLE
    assert hasher.hexdigest() == hashlib.sha256(WHOLE).hexdigest()


def test_rule054_200_despite_resume_offset_hashes_only_the_new_body(di, tmp_path):
    target = tmp_path / "f.part"
    target.write_bytes(OLD)
    hasher = hashlib.sha256()
    di.stream_to_file(
        FakeResponse(200, {}, NEW),
        str(target),
        len(NEW),
        lambda p: None,
        hasher,
        len(OLD),
    )
    assert target.read_bytes() == NEW
    assert hasher.hexdigest() == hashlib.sha256(NEW).hexdigest()


def test_rule054_200_progress_counts_from_zero(di, tmp_path):
    target = tmp_path / "f.part"
    target.write_bytes(OLD)
    seen = []
    di.stream_to_file(
        FakeResponse(200, {}, NEW), str(target), len(NEW), seen.append, None, len(OLD)
    )
    assert seen == [80, 100]


def test_rule054_no_resume_offset_writes_fresh_file(di, tmp_path):
    target = tmp_path / "f.part"
    target.write_bytes(b"stale")
    hasher = hashlib.sha256()
    di.stream_to_file(
        FakeResponse(200, {}, NEW), str(target), len(NEW), lambda p: None, hasher
    )
    assert target.read_bytes() == NEW
    assert hasher.hexdigest() == hashlib.sha256(NEW).hexdigest()


def test_rule054_206_with_zero_offset_is_not_a_resume(di, tmp_path):
    target = tmp_path / "f.part"
    target.write_bytes(b"stale")
    hasher = hashlib.sha256()
    di.stream_to_file(
        partial_response(0), str(target), len(NEW), lambda p: None, hasher, 0
    )
    assert target.read_bytes() == NEW
    assert hasher.hexdigest() == hashlib.sha256(NEW).hexdigest()


def test_rule054_progress_percent_is_floor_of_downloaded_over_total(di, tmp_path):
    body = bytes(10000)
    seen = []
    di.stream_to_file(
        FakeResponse(200, {}, body), str(tmp_path / "f"), 10000, seen.append
    )
    assert seen == [40, 81, 100]
    assert all(type(p) is int for p in seen)


def test_rule054_progress_counts_resumed_bytes(di, tmp_path):
    target = tmp_path / "f.part"
    target.write_bytes(bytes(5000))
    seen = []
    di.stream_to_file(
        partial_response(5000, bytes(5000)), str(target), 10000, seen.append, None, 5000
    )
    assert seen == [90, 100]


@pytest.mark.parametrize("total", [0, -1])
def test_rule054_no_progress_call_when_total_is_not_positive(di, tmp_path, total):
    seen = []
    di.stream_to_file(
        FakeResponse(200, {}, bytes(9000)), str(tmp_path / "f"), total, seen.append
    )
    assert seen == []
    assert (tmp_path / "f").stat().st_size == 9000


def test_rule054_reads_in_4096_byte_chunks_until_empty(di, tmp_path):
    response = FakeResponse(200, {}, bytes(9000))
    di.stream_to_file(response, str(tmp_path / "f"), 0, lambda p: None)
    assert response.read_sizes == [4096] * 4
    assert response.consumed == 9000


def test_rule054_resume_rehash_reads_existing_file_in_chunks(di, tmp_path):
    target = tmp_path / "f.part"
    target.write_bytes(OLD)
    hasher = hashlib.sha256()
    di.stream_to_file(
        partial_response(len(OLD)), str(target), 0, lambda p: None, hasher, len(OLD)
    )
    assert hasher.hexdigest() == hashlib.sha256(WHOLE).hexdigest()
