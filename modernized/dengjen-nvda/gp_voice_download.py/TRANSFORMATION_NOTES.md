# Transformation notes: gp/voice_download.py → Python 3.13 package

Legacy: `addon/globalPlugins/dengjen_tts_global_plugin/voice_download.py` (725 lines).
New: `src/main/` (5 files, ~840 lines). The facade `voice_download.py` keeps every name the voice manager and the GUI import.

Wording (approved 2026-12-07): other modules are named without their file names. The rule trace ties a rule to this module when these notes name the rule's source file.

## Result

- Tests: 173 passed, 0 failed (`test-results/junit.xml`). 140 pin unchanged legacy behavior; 33 (`intended_change`) pin the approved changes and fail on legacy by design.
- equivalence cases executed: 26 development + 15 fresh. Development: 22 same, 4 differ. Fresh: 15 same.
- The 4 differences are the approved intended changes X01 (RULE-057), X03 (RULE-060), X04 (RULE-062), X05 (SEC-010). A person must record them as approved; nothing is approved here. X02 (RULE-060 `.tgz`) and X06 (RULE-057 config key) are identical because their inputs do not reach the changed branch; the 33 tests cover them.
- Canary: `_read_members` total-size check `total > max_total_bytes` → `>=` in a scratch copy → 1 test failed (`test_sec010_archive_at_total_size_limit_is_accepted`).
- Equivalence is executed, not trace-based: legacy ran here against fake NVDA/wx modules and a scripted fake network. No real network or gRPC server was called.

## Mapping

| Legacy lines | New | Behavior |
|---|---|---|
| 1–65 constants | `catalog.py`, `archive_install.py` | URLs, cache names, MeloTTS constants |
| 67–199 enums, dataclasses | `catalog.py` | `PiperVoice*` model, preview and RT URLs |
| 201–294 `PiperVoiceDownloader` | `downloaders.py` | download, md5 check, staged install |
| 297–378 `_pin_for`, `PiperRTVoiceDownloader` | `downloaders.py` | pin lookup, SHA-256 check, archive install |
| 381–428 key derivation | `archive_install.py` | key from filename, else from config |
| 431–575 MeloTTS helpers | `archive_install.py` | manifest, language, model file, replace |
| 578–642 archive install | `archive_install.py`, `fs_safety.py`, facade | Piper and MeloTTS install, limits |
| 645–725 catalog and cache | `catalog.py` | cache, bundled fallback, installed filter |

## Deliberate deviations (approved at the plan gate)

- RULE-056: a failed Piper copy leaves nothing in the voice folder except `.downloads` (staging folder, then rename).
- RULE-057: file paths and voice keys that are absolute, drive-qualified or contain `..` are rejected before any write.
- RULE-060: `.tgz` accepted; nested model files rejected; keys that resolve outside the voices folder rejected; a failed install leaves nothing.
- RULE-062: replacing an installed MeloTTS voice needs `confirm_replace(voice_key)` to return True; no callback means refuse.
- SEC-010: member count and total bytes capped; a download larger than its catalog size or pinned size is rejected.
- Review hardening (not in the tests): member names with Windows device names, `:`, trailing dot or space, or control characters are rejected; names that collide case-insensitively are rejected; Piper installs ignore non-file and nested JSON members; publishing over an existing Piper voice is now atomic (merge into staging, then swap).

## Not migrated

- Legacy module-level helper `_voice_key_from_filename` stays as a private function with the same regex; no dead code was carried over.
- The RULE-058 card says a size mismatch deletes the archive. Legacy only deletes on a SHA-256 mismatch; the new code matches legacy.

## Open choices for a person

- Default limits `MAX_ARCHIVE_MEMBERS = 256`, `MAX_ARCHIVE_TOTAL_BYTES = 2 GiB`: approved by the user in session (2026-12-06).
- Nested-path rejection covers extractable `*.onnx` model files and MeloTTS manifests only.
- The RT downloader reads the default limits, not patched facade values.
- Windows path semantics and HTTP 416 resume are not pinned by tests.

## Follow-ups

- The voice manager (next module) calls `install_voice_from_tar_archive` without `confirm_replace`; reinstalling a MeloTTS voice now raises `ReplaceDeclinedError`. It must pass a `gui.messageBox` confirmation.
- The Kokoro downloader shares the archive and download helpers; reuse `fs_safety.py`.
- Architecture review, items not applied (MEDIUM/LOW): `swap_in` has a window with no target and leaves `.staging_*`/`.old` folders after a crash (add a startup sweep and make the scanner skip them); `_piper_key` reads JSON unguarded; JSON members are read fully (add a ~1 MiB cap); MeloTTS and Piper differ on sidecar write failure; the catalog cache is written in place (write to a temp file, then `os.replace`); a catalog size of 0 disables the per-file cap; matching files stay in `.downloads` after a hash failure; the model dataclasses are mutable; redundant `exc_info=True`; broad `except Exception` in `catalog.py`; duplicated limit constants in the facade; import order in `downloaders.py`.

## Side by side: SEC-010 / archive limit (new behavior)

Legacy `install_voice_from_tar_archive` extracted whatever the archive held. New `_read_members` (`archive_install.py`) reads the member list first and raises `ArchiveLimitError` when the count or total bytes exceed the limits, before any file is written.
