"""Public surface imported by piper_plus_download, japanese_dictionary_download, voice_download,
kokoro_download and voice_manager. Each test names the rule whose behaviour the symbol carries."""

import inspect
import os
from concurrent.futures import ThreadPoolExecutor

import pytest


@pytest.mark.parametrize(
    "name, signature",
    [
        ("hosting_url", "(setting, default)"),
        ("normalize_hosting_url", "(override, default)"),
        ("get_with_cert_fallback", "(url, **kwargs)"),
        ("follow_redirects", "(url, label, headers=None, *, sha256_checked=False)"),
        ("resumable_partial_size", "(target_file, expected_size)"),
    ],
)
def test_rule051_to_054_function_signature(di, name, signature):
    assert str(inspect.signature(getattr(di, name))) == signature


def test_rule054_stream_to_file_signature_keeps_legacy_prefix(di):
    params = list(inspect.signature(di.stream_to_file).parameters.values())
    assert [(p.name, p.default) for p in params[:6]] == [
        ("response", inspect.Parameter.empty),
        ("target_file", inspect.Parameter.empty),
        ("total_size", inspect.Parameter.empty),
        ("progress_callback", inspect.Parameter.empty),
        ("hasher", None),
        ("resume_offset", 0),
    ]
    extra = [p.name for p in params[6:]]
    assert extra in ([], ["max_bytes"])


def test_rule055_base_voice_downloader_constructor_signature(di):
    assert str(inspect.signature(di.BaseVoiceDownloader)) == "(voice, success_callback)"
    assert issubclass(di.VoiceInstallError, Exception)


def test_rule052_to_054_module_constants(di):
    assert isinstance(di.THREAD_POOL_EXECUTOR, ThreadPoolExecutor)
    assert di.REDIRECT_STATUSES == (301, 302, 303, 307, 308)
    assert di.REDIRECT_LIMIT == 5
    assert di.DOWNLOAD_CHUNK_SIZE == 4096
    assert os.path.basename(di.CACERT_PATH) == "cacert.pem"
