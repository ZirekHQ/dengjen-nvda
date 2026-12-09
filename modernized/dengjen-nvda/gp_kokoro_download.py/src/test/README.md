# gp/kokoro_download.py characterization tests

Legacy module: `addon/globalPlugins/dengjen_tts_global_plugin/kokoro_download.py` and `kokoro_pins.py`. The rewrite lives in
`src/main/` as `kokoro_download.py`, `kokoro_install.py` and `kokoro_pins.py`.

RULE-065 and RULE-066 are marked wrong on their cards: the tests pin the current code (revision and SHA-256 pins, staged
install with swap, restore and recovery), not the card text.

- `test_public_api.py`: names, constants, presets, pins, `build_kokoro_config`, `is_installed`.
- `test_download.py`: `_download_to_file` and `_download_work` (RULE-051, 052, 055, 065, 066).
- `test_lifecycle.py`: downloader folder, titles, messages, success and failure flows (RULE-055).
- `test_install.py`: staged install, swap, restore, crash recovery (RULE-066).
- `test_size_cap.py`: `intended_change` (SEC-010), new implementation only.

Every other test runs twice, as `[legacy]` and `[new]`. A missing legacy source aborts the run; a missing
`src/main/kokoro_download.py` fails every `new` case. Nothing skips.

## Run

From `gp_kokoro_download.py/`:

    uv run --no-project --python 3.13 --with pytest python -m pytest -c pytest.ini src/test -p no:cacheprovider

Legacy side only: add `-k "legacy"` (one name per case id; no test function name contains "legacy").

Overrides: `KOKORO_LEGACY_ROOT` (the `legacy/dengjen-nvda` folder), `KOKORO_IMPL` (folder of the rewrite), `INFRA_DIR`
(rewritten `download_infra.py`; legacy cases always use the legacy one).

## What the rewrite must keep patchable

Tests patch `follow_redirects`, `DENGJEN_KOKORO_VOICES_DIR`, `KOKORO_SHA256` and `KOKORO_SIZE` on `kokoro_download`.
Failures are injected globally on `shutil.copy`, `shutil.rmtree`, `Path.rename`, `Path.write_text` and
`voice_metadata.write`, so the install must copy, remove, rename and write through those.

## Add a case

Name it `test_ruleNNN_<behavior>`, take the `kk` fixture (or `new_kk` with the `intended_change` mark), script HTTP with
`serve` / `serve_all`, pin fake bodies with `pin`, and assert on `support.tree` / `support.snapshot`.
