# gp/download_infra.py characterization tests

Legacy module: `addon/globalPlugins/dengjen_tts_global_plugin/download_infra.py`.

- `test_rule051_mirror_override.py`: `normalize_hosting_url`, `hosting_url`.
- `test_rule052_redirects.py`: `follow_redirects` (200/206 only, redirect limit, HTTPS-only unless `sha256_checked`).
- `test_rule053_cert_fallback.py`: `get_with_cert_fallback` and the streaming variant, one retry with the vendored CA bundle.
- `test_rule054_resume.py`: `resumable_partial_size`, `stream_to_file` (legacy behaviour).
- `test_rule054_changes.py`: approved changes (`intended_change`): Content-Range check on resume, `max_bytes` (SEC-010).
- `test_rule055_downloader.py`: `BaseVoiceDownloader`.
- `test_public_api.py`: names, signatures and constants other modules import.

`IMPL_DIR` selects the implementation directory (default `../main`). A missing
`download_infra.py` there fails the run. Each test loads a fresh copy of the module as
`dl_pkg.download_infra` inside a fake package (providing `DENGJEN_VOICES_DIR` and `helpers`), so the
relative import works for legacy and rewrite alike. NVDA, wx and mureq are plain stub classes in
`src/test/support.py`; `fake_ca.pem` is a throwaway self-signed CA used as the stand-in `cacert.pem`.
Tests are offline.

Run from the repo root, with `M=modernized/dengjen-nvda/gp/download_infra.py`:

    PYTHONDONTWRITEBYTECODE=1 uv run --no-project --isolated --python 3.13 --with pytest==9.2.0 \
        pytest -c $M/pytest.ini $M/src/test -p no:cacheprovider

Against legacy, copy `download_infra.py` into a scratch directory, set `IMPL_DIR` to it and add
`-m "not intended_change"`. The `intended_change` tests must fail there.

New case: put `rule0NN` in the test name, load the module with the `di` fixture, script HTTP with
`serve(*outcomes)` (exceptions are raised, responses returned) and build bodies with
`support.FakeResponse`. Give every 206 body a correct `Content-Range` header so the same test passes
against the rewrite.
