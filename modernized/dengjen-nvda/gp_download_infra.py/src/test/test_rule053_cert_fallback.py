"""RULE-053 (P0): one retry with the vendored CA bundle, only for a certificate verification failure."""

import ssl
from http.client import HTTPException

import pytest
from support import FakeResponse, cert_error, ok, other_ssl_error


@pytest.fixture
def context_spy(monkeypatch):
    real = ssl.create_default_context
    created = []

    def spy(*args, **kwargs):
        context = real(*args, **kwargs)
        created.append((args, kwargs, context))
        return context

    monkeypatch.setattr(ssl, "create_default_context", spy)
    return created


def test_rule053_get_without_error_makes_one_plain_call(di, serve):
    response = FakeResponse()
    fake = serve(response)
    assert di.get_with_cert_fallback("https://h/a", timeout=5) is response
    assert fake.calls == [("get", "https://h/a", {"timeout": 5})]


def test_rule053_get_retries_once_with_vendored_bundle_on_cert_failure(
    di, serve, context_spy
):
    response = FakeResponse()
    fake = serve(cert_error(), response)
    assert di.get_with_cert_fallback("https://h/a", timeout=5) is response
    assert fake.calls[0][2] == {"timeout": 5}
    retry = fake.calls[1][2]
    assert set(retry) == {"timeout", "ssl_context"}
    context = retry["ssl_context"]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.cert_store_stats()["x509_ca"] == 1
    assert context_spy[0][1] == {"cafile": di.CACERT_PATH}


def test_rule053_get_second_cert_failure_propagates_after_exactly_one_retry(di, serve):
    fake = serve(cert_error(), cert_error(), FakeResponse())
    with pytest.raises(HTTPException):
        di.get_with_cert_fallback("https://h/a")
    assert len(fake.calls) == 2


@pytest.mark.parametrize(
    "error",
    [HTTPException("no cause"), other_ssl_error()],
    ids=["no-cause", "ssl-error-not-cert"],
)
def test_rule053_get_other_http_exception_is_reraised_without_retry(di, serve, error):
    fake = serve(error, FakeResponse())
    with pytest.raises(HTTPException) as caught:
        di.get_with_cert_fallback("https://h/a")
    assert caught.value is error
    assert len(fake.calls) == 1


def test_rule053_get_non_http_exception_is_not_retried(di, serve):
    fake = serve(OSError("down"), FakeResponse())
    with pytest.raises(OSError):
        di.get_with_cert_fallback("https://h/a")
    assert len(fake.calls) == 1


def test_rule053_fallback_context_is_created_once_and_shared(di, serve, context_spy):
    fake = serve(cert_error(), FakeResponse(), cert_error(), FakeResponse())
    di.get_with_cert_fallback("https://h/a")
    di.get_with_cert_fallback("https://h/b")
    assert len(context_spy) == 1
    assert fake.calls[1][2]["ssl_context"] is fake.calls[3][2]["ssl_context"]


def test_rule053_cacert_path_is_cacert_pem_in_vendored_lib_dir(di):
    import support

    assert di.CACERT_PATH == str(support.LIB_DIR / "cacert.pem")


def test_rule053_stream_variant_plain_success_passes_headers_and_kwargs(di, serve):
    response = ok()
    fake = serve(response)
    with di._yield_response_with_cert_fallback(
        "GET", "https://h/a", headers={"Range": "bytes=5-"}, timeout=3
    ) as got:
        assert got is response
        assert response.closed is False
    assert response.closed is True
    assert fake.calls == [
        ("GET", "https://h/a", {"headers": {"Range": "bytes=5-"}, "timeout": 3})
    ]


def test_rule053_stream_variant_retries_once_with_vendored_bundle(
    di, serve, context_spy
):
    response = ok()
    fake = serve(cert_error(), response)
    with di._yield_response_with_cert_fallback(
        "GET", "https://h/a", headers={"X": "1"}, timeout=3
    ) as got:
        assert got is response
    retry = fake.calls[1]
    assert retry[:2] == ("GET", "https://h/a")
    assert set(retry[2]) == {"headers", "timeout", "ssl_context"}
    assert retry[2]["headers"] == {"X": "1"}
    assert retry[2]["ssl_context"].verify_mode == ssl.CERT_REQUIRED
    assert context_spy[0][1] == {"cafile": di.CACERT_PATH}
    assert response.closed is True


def test_rule053_stream_variant_second_cert_failure_propagates(di, serve):
    fake = serve(cert_error(), cert_error(), ok())
    with (
        pytest.raises(HTTPException),
        di._yield_response_with_cert_fallback("GET", "https://h/a"),
    ):
        pytest.fail("must not yield")
    assert len(fake.calls) == 2


@pytest.mark.parametrize(
    "error",
    [HTTPException("no cause"), other_ssl_error()],
    ids=["no-cause", "ssl-error-not-cert"],
)
def test_rule053_stream_variant_other_http_exception_is_reraised_without_retry(
    di, serve, error
):
    fake = serve(error, ok())
    with (
        pytest.raises(HTTPException) as caught,
        di._yield_response_with_cert_fallback("GET", "https://h/a"),
    ):
        pytest.fail("must not yield")
    assert caught.value is error
    assert len(fake.calls) == 1


def test_rule053_stream_variant_cert_error_raised_in_body_is_not_retried(di, serve):
    fake = serve(ok(), ok())
    with (
        pytest.raises(HTTPException),
        di._yield_response_with_cert_fallback("GET", "https://h/a"),
    ):
        raise cert_error()
    assert len(fake.calls) == 1


def test_rule053_stream_variant_shares_the_cached_context_with_get(
    di, serve, context_spy
):
    fake = serve(cert_error(), FakeResponse(), cert_error(), ok())
    di.get_with_cert_fallback("https://h/a")
    with di._yield_response_with_cert_fallback("GET", "https://h/b"):
        pass
    assert len(context_spy) == 1
    assert fake.calls[1][2]["ssl_context"] is fake.calls[3][2]["ssl_context"]
