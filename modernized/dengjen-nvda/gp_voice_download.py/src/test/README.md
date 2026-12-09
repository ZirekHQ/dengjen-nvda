# gp/voice_download.py characterization tests

Legacy module: `addon/globalPlugins/dengjen_tts_global_plugin/voice_download.py`. The rewrite is a package split behind a
facade `src/main/voice_download.py`; tests use only the facade's public names.

- `test_public_api.py`: names that `voice_manager.py`, `piper_plus_download.py`, `__init__.py` import, plus constants.
- `test_catalog_model.py`: catalog parsing and sorting, quality/language text, file types, preview and RT URLs (RULE-051 overrides).
- `test_rule056_piper_downloader.py`: `PiperVoiceDownloader` (RULE-056), catalog path/key containment (RULE-057), per-file size cap (SEC-010).
- `test_rule058_rt_downloader.py`: `PiperRTVoiceDownloader`, pin lookup, SHA-256 check, install, size cap.
- `test_rule059_060_piper_archive.py`: voice key (RULE-059), local Piper archive install (RULE-060), archive limits (SEC-010).
- `test_rule061_062_melotts.py`: MeloTTS acceptance (RULE-061), staging/swap and replacement (RULE-062).
- `test_rule063_064_catalog.py`: catalog source order (RULE-063), installed voices leave the list (RULE-064).

Tests marked `intended_change` assert approved NEW behavior (reviewers marked the legacy behavior wrong). They must fail
against legacy and pass against the rewrite. Everything else is characterization and must pass on both.

## Harness

`VOICE_DOWNLOAD_IMPL` selects the directory holding `voice_download.py` (default `src/main`; a missing file aborts the run).
Each test loads a fresh copy as `dl_pkg.voice_download` inside a fake package (`support.load`) that provides
`DENGJEN_VOICES_DIR` (a tmp folder), `helpers`, `DengjenTextToSpeechSystem` (installed-voice list and `get_voice_variants`) and
`DengjenGrpcBackend`. Siblings: `download_infra` comes from `../gp_download_infra.py/src/main` (override `INFRA_DIR`);
`piper_sources` and `rt_pins` from the legacy folder (override `SIBLING_DIR`); `voice_metadata` from the legacy synth driver.
NVDA, wx and mureq are plain stub classes in `support.py`. HTTP is a scripted fake (`serve(*outcomes)`); no network.

## Run

From the module folder (`gp_voice_download.py/`):

    uv run --no-project --python 3.13 --with pytest python -m pytest -c pytest.ini src/test -p no:cacheprovider

Against legacy: copy the legacy `voice_download.py` into a scratch folder outside the repo, set `VOICE_DOWNLOAD_IMPL` to it and
run with `-m "not intended_change"` (all pass); with `-m intended_change` all must fail.

## Assumed names in the rewrite (to be approved)

- `install_voice_from_tar_archive(tar_path, voices_dir, *, confirm_replace=None)`: `confirm_replace(voice_key) -> bool`; omitted means refuse.
- Facade constants `MAX_ARCHIVE_MEMBERS` and `MAX_ARCHIVE_TOTAL_BYTES` (limit is "greater than", so equal passes), read at call time.
- Rejections raise any `Exception` (tests do not pin the type); the downloaders reject an escaping path or key at construction or in `download_voice_files`.

## Add a case

Name it `test_ruleNNN_<behavior>`, build archives with `support.make_tar`, catalogs with `support.voice_dict`, script HTTP with
`serve(...)`, and assert on `support.tree(...)` of the voices folder. Add `@pytest.mark.intended_change` only for approved new behavior.
