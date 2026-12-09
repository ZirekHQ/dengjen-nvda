# Transformation notes: gp/download_infra.py

Target: Python 3.13 (NVDA add-on). Legacy: `addon/globalPlugins/dengjen_tts_global_plugin/download_infra.py` at `12f2533` (306 lines). New: `src/main/download_infra.py` (355 lines). Legacy ran here, so equivalence is measured by running both, not trace-based.

## Mapping

| Behavior | Legacy lines | New |
|---|---|---|
| RULE-051 mirror override | 51-66 | `_is_https_url_with_host`, `normalize_hosting_url`, `hosting_url` |
| RULE-053 cert fallback | 69-115 | `_fallback_ssl_context`, `_is_os_trust_store_gap`, `get_with_cert_fallback`, `_enter_response`, `_yield_response_with_cert_fallback` |
| RULE-052 redirects, acceptance | 117-157 | `_redirect_target`, `_require_downloadable`, `follow_redirects` |
| RULE-054 resume | 160-196 | `resumable_partial_size`, `_require_resume_offset`, `_hash_file`, `_copy_body`, `stream_to_file` |
| RULE-055 completion, failure | 199-306 | `VoiceInstallError`, `BaseVoiceDownloader` split into `_on_download_complete`, `_report_success`, `_report_failure` |

Public names, signatures and the private `_yield_response_with_cert_fallback` are unchanged (pinned by `test_public_api.py`).

## Deliberate deviations (approved 2026-12-06)

1. RULE-054: a 206 whose `Content-Range` start differs from `resume_offset`, or has no parseable `Content-Range`, raises `RuntimeError`. The partial file stays untouched. Legacy took any 206 on trust.
2. SEC-010: `stream_to_file(..., *, max_bytes=None)`. A body that passes `max_bytes` (resumed bytes counted) stops reading, deletes the file and raises `RuntimeError`. Exactly `max_bytes` passes. No caller passes it yet.
3. RULE-052: card is stale; current behavior (HTTPS-only redirects unless `sha256_checked`) is pinned unchanged.

## Repository test changes (approved 2026-12-07)

`tests/test_download_infra.py` (one test) and `tests/test_voice_download.py` (two tests) add the `Content-Range` header to their fake 206 replies, as deviation 1 requires. Assertions are unchanged. Both files ship with the porting PR. With the new `download_infra` and Kokoro files, `tests/` gives 1291 passed, 30 skipped in the Windows VM.

## Not migrated

Nothing dropped. Quirks pinned as-is: `normalize_hosting_url("https://")` logs `'https:'`; `follow_redirects` closes each redirect response before following.

## Evidence

- Tests: 182 passed (167 characterization, 15 intended-change) on Python 3.13.15, pytest 9.2.0. `test-results/junit.xml`. Against legacy, the 167 pass and the 15 fail as designed.
- equivalence cases executed: 34. Legacy vs new: same 34, differs 0 (`analysis/dengjen-nvda/equivalence/download_infra.py/EQUIVALENCE.json`). The 34 cases avoid the two intended changes.
- Canary: flipped the HTTPS check in `_redirect_target` (`== "https"` to `!= "https"`) in a scratch copy → 30 tests failed. Result: `analysis/dengjen-nvda/equivalence/canary/download_infra.py/junit.xml`.
- `ruff check` and `ruff format --check` pass.

## Side by side (stream_to_file resume path)

Legacy 183-192 inlines the resume check, the re-hash and the copy loop in one function. New splits them: `_require_resume_offset` (new check), `_hash_file`, `_copy_body` (adds the cap), keeping the open mode and progress math identical.

## Architecture review (sonnet critic): 0 HIGH, nothing applied

- MEDIUM, left for a decision: delete the partial file on a bad `Content-Range` (approved design keeps it untouched, and the callers restart at byte 0); check the partial size against `resume_offset` before appending (new behavior, not approved).
- LOW, left: `_copy_body` parameter count (a private exception would simplify it); fold `_enter_response` back inline; `Path` used only for `unlink`; early `Content-Length` check against `max_bytes`.
- Kept on purpose: `RULE-0NN` comments (the transform skill requires the rule links; strip them if the analysis folder is not committed).
- Legacy issues, unchanged: two downloaders for one voice key share `download_dir`; the module-level `ThreadPoolExecutor` is never shut down.

## Follow-ups for later modules

- Callers pass `max_bytes`; archive and member caps belong to `kokoro_download` and `voice_manager`.
- A non-numeric `Content-Length` breaks callers (not this module).
- Callers must handle the new `RuntimeError` from a bad 206 by restarting at byte 0.
