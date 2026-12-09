"""RULE-052: follow_redirects acceptance policy. Decision: keep the current behaviour (200/206 only,
non-HTTPS redirects only with sha256_checked=True)."""

import pytest
from support import FakeResponse, ok, redirect

CODES = (301, 302, 303, 307, 308)
HEADERS = {"Range": "bytes=10-", "User-Agent": "dengjen-test"}


def run(di, url="https://h/a", label="LBL", **kwargs):
    with di.follow_redirects(url, label, **kwargs) as response:
        return response


def test_rule052_constants(di):
    assert di.REDIRECT_STATUSES == CODES
    assert di.REDIRECT_LIMIT == 5


@pytest.mark.parametrize("status", [200, 206])
def test_rule052_accepts_only_200_and_206(di, serve, status):
    response = ok(status=status)
    serve(response)
    assert run(di) is response


@pytest.mark.parametrize("status", [201, 204, 304, 400, 403, 404, 416, 500, 503])
def test_rule052_other_status_raises_naming_label_and_status(di, serve, status):
    serve(ok(status=status))
    with pytest.raises(RuntimeError) as caught:
        run(di, label="Piper voice")
    assert str(caught.value) == f"Download failed for Piper voice (status {status})"


@pytest.mark.parametrize("status", CODES)
def test_rule052_follows_each_redirect_code_to_https_target(di, serve, status):
    final = ok()
    fake = serve(redirect(status, "https://cdn.example/f"), final)
    assert run(di, headers=HEADERS) is final
    assert fake.urls == ["https://h/a", "https://cdn.example/f"]


@pytest.mark.parametrize("status", CODES)
def test_rule052_headers_are_passed_on_every_hop(di, serve, status):
    fake = serve(redirect(status, "https://x/1"), redirect(status, "/2"), ok())
    run(di, headers=HEADERS)
    assert [call[2]["headers"] for call in fake.calls] == [HEADERS] * 3
    assert all(call[0] == "GET" for call in fake.calls)


def test_rule052_headers_default_to_none(di, serve):
    fake = serve(ok())
    run(di)
    assert fake.calls[0][2] == {"headers": None}


@pytest.mark.parametrize("status", CODES)
def test_rule052_relative_location_resolves_against_current_url(di, serve, status):
    fake = serve(redirect(status, "/abs/path"), redirect(status, "sibling"), ok())
    run(di, url="https://h/dir/file")
    assert fake.urls == [
        "https://h/dir/file",
        "https://h/abs/path",
        "https://h/abs/sibling",
    ]


@pytest.mark.parametrize("status", CODES)
@pytest.mark.parametrize("target", ["http://cdn.example/f", "ftp://cdn.example/f"])
def test_rule052_non_https_redirect_raises_without_sha256_check(
    di, serve, status, target
):
    fake = serve(redirect(status, target), ok())
    with pytest.raises(RuntimeError) as caught:
        run(di, label="Kokoro model")
    assert str(caught.value) == "Redirect while downloading Kokoro model is not HTTPS"
    assert fake.urls == ["https://h/a"]


@pytest.mark.parametrize("status", CODES)
def test_rule052_non_https_redirect_followed_when_sha256_checked(di, serve, status):
    final = ok()
    fake = serve(redirect(status, "http://cdn.example/f"), final)
    assert run(di, headers=HEADERS, sha256_checked=True) is final
    assert fake.urls == ["https://h/a", "http://cdn.example/f"]
    assert [call[2]["headers"] for call in fake.calls] == [HEADERS, HEADERS]


def test_rule052_explicit_sha256_checked_false_is_the_default(di, serve):
    serve(redirect(302, "http://x/f"), ok())
    with pytest.raises(RuntimeError, match="not HTTPS"):
        run(di, sha256_checked=False)


def test_rule052_sha256_checked_is_keyword_only(di):
    with pytest.raises(TypeError):
        di.follow_redirects("https://h/a", "L", None, True)


def test_rule052_uppercase_https_scheme_in_location_counts_as_https(di, serve):
    final = ok()
    serve(redirect(302, "HTTPS://CDN.example/f"), final)
    assert run(di) is final


@pytest.mark.parametrize("status", CODES)
@pytest.mark.parametrize("location", [None, ""])
def test_rule052_redirect_without_location_raises_value_error(
    di, serve, status, location
):
    serve(redirect(status, location))
    with pytest.raises(ValueError, match="Redirect without Location header."):
        run(di)


def test_rule052_five_redirects_then_too_many_redirects(di, serve):
    fake = serve(*[redirect(302, f"https://h/{n}") for n in range(6)])
    with pytest.raises(RuntimeError) as caught:
        run(di, label="Dictionary")
    assert str(caught.value) == "Too many redirects while downloading Dictionary"
    assert len(fake.calls) == 5


def test_rule052_four_redirects_then_success_on_fifth_request(di, serve):
    final = ok()
    fake = serve(*[redirect(301, f"https://h/{n}") for n in range(4)], final)
    assert run(di) is final
    assert len(fake.calls) == 5


@pytest.mark.parametrize(
    "content_type",
    [
        "text/html",
        "TEXT/HTML; charset=utf-8",
        "application/xml",
        "Text/XML",
        "application/xhtml+xml",
    ],
)
def test_rule052_html_or_xml_content_type_raises(di, serve, content_type):
    serve(ok(content_type))
    with pytest.raises(RuntimeError) as caught:
        run(di, label="L")
    assert str(caught.value) == (
        f"Wrong content-type while downloading L: {content_type.lower()}"
    )


@pytest.mark.parametrize(
    "content_type",
    [
        "application/json",
        "application/octet-stream",
        "binary/octet-stream",
        "text/plain",
        None,
    ],
)
def test_rule052_other_or_missing_content_type_is_accepted(di, serve, content_type):
    response = ok(content_type)
    serve(response)
    assert run(di) is response


def test_rule052_content_type_is_checked_on_206_too(di, serve):
    serve(ok("text/html", status=206))
    with pytest.raises(RuntimeError, match="Wrong content-type"):
        run(di)


def test_rule052_response_stays_open_inside_block_and_closes_after(di, serve):
    response = ok()
    serve(response)
    with di.follow_redirects("https://h/a", "L") as got:
        assert got is response
        assert response.closed is False
    assert response.closed is True


def test_rule052_redirect_responses_are_closed_before_following(di, serve):
    first = redirect(302, "https://h/b")
    final = ok()
    serve(first, final)
    run(di)
    assert first.closed is True


def test_rule052_rejected_response_is_closed(di, serve):
    bad = FakeResponse(500)
    serve(bad)
    with pytest.raises(RuntimeError):
        run(di)
    assert bad.closed is True
