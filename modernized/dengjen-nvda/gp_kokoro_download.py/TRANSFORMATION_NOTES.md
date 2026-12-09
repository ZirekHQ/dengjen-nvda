# gp/kokoro_download.py → Python 3.13

27 of 28 compared cases are byte-identical. The one difference (C23, the SEC-010 size cap) is intended and waits for a person to approve it, so `compare.py` reports NOT PROVEN.

Oracle: `addon/globalPlugins/dengjen_tts_global_plugin/kokoro_download.py` and `kokoro_pins.py` at 12f2533. RULE-065 and RULE-066 are marked wrong in review, so the pinned, staged code shipped in #384 is the oracle, not the rule text. The legacy code ran, so the proof is dual execution, with NVDA, wx and the network faked.

## Results (Windows guest, Python 3.13.7)

| Check | Result |
|---|---|
| Module suite | 180 passed (82 legacy, 82 new, 16 intended change) |
| `equivalence cases executed` | 28 |
| `compare.py` | 27 same, 1 differs (C23), 0 approved |
| Canary | `Canary: removed the previous-voice restore in _swap_in → 2 tests failed` |
| Repo Kokoro and redirect tests on new code | 43 passed |
| Whole repo `tests/`, new Kokoro | 1288 passed, 3 failed, 30 skipped |
| Whole repo `tests/`, legacy Kokoro | 1288 passed, 3 failed, 29 skipped |

Both repo runs use the new `download_infra`. The same 3 resume tests fail in both (`Resumed download has no usable Content-Range header`), so they come from that module. The extra skip is one `test_translations.py` case for the added source file.

Evidence: `analysis/dengjen-nvda/equivalence/gp_kokoro_download.py/` and `test-results/junit.xml`.

Masks, applied by `run_equiv.py`: the per-run temp folder becomes `<ROOT>` (separators unified only in paths under it), and the random staging suffix becomes `<ID>`. Logs are compared as level, message and keyword names, not keyword values.

## Mapping

Legacy lines are in `kokoro_download.py`.

| Behavior | Legacy | New |
|---|---|---|
| Constants, preset names | 39-121 | `kokoro_download.py:34-112` |
| File list and order | 169, 262-265 | `kokoro_download.py:114-119` |
| Voice config | 123-132 | `kokoro_download.py:122-130` |
| Download and SHA-256 check (RULE-065) | 134-161 | `kokoro_download.py:133-166` |
| Staging, config.json last (RULE-066) | 163-175 | `kokoro_install.py:56-67` |
| Swap and restore | 177-191 | `kokoro_install.py:69-83` |
| Discard, crash recovery | 193-210 | `kokoro_install.py:85-91`, `47-54` |
| Replace sequence | 212-229 | `kokoro_install.py:27-44` |
| Downloader (RULE-055) | 231-290 | `kokoro_download.py:173-223` |
| Catalog | 292-300 | `kokoro_download.py:226-233` |
| Pins | `kokoro_pins.py:1-68` | `kokoro_pins.py`, plus `KOKORO_SIZE` |

## Deviations

- SEC-010 (the one behavior change): a body larger than its pinned size is deleted and raises `RuntimeError`.
- Install logic moved to `kokoro_install.py`, taking a `VoiceContents` value.
- `fs_safety.swap_in` is not reused: it deletes a stale backup first.
- No download resume added.

Differences the cases do not cover, both unreachable from the downloader: an unpinned path now raises `KeyError` before writing; the file list is built at import, so mutating `KOKORO_PRESET_NAMES` at runtime no longer changes it.

## Legacy oddities kept

- A non-numeric `Content-Length` fails the download.
- An old backup that cannot be removed fails the install during recovery, but only warns after a successful swap.
- A missing download result raises a bare `KeyError`.

## Not migrated

Nothing: the module had no dead code to drop.

## Test and data changes

- `src/test/test_download.py`: `test_rule055_interrupted_stream_keeps_the_partial_file` now fetches a voice file, because its body exceeded the tokenizer's cap (approved).
- `tests/test_kokoro_download.py`: patches `shutil.copy` instead of the module's `shutil` (approved). Assertions unchanged. It ships with the porting PR.
- The first draft of `kokoro_pins.py` had 43 of 56 hashes mistyped. The row-for-row check and the pin-table test caught it; the file is now a byte copy of legacy plus sizes. Never type pins by hand.
- Pin sizes and hashes were checked against Hugging Face's file listing at the pinned revision. The tests only repeat the constants.

## Reviews

Overfitting check: no test-shaped code. Fixed: `voices/` is created before any copy again, and the runner now compares log messages, keeps backslashes outside temp paths, and covers stuck staging (C24).

Architecture critic:
- HIGH, repo test patches `kokoro_download.shutil`: already covered by the edited test above.
- MEDIUM, drop `VoiceContents.file_names`: rejected, a missing download would install silently (C19).
- LOW, applied: re-pin note on voice sizes, `-> str` on message hooks.
- LOW, open: the size-limit error names no file (fix in `download_infra`); `exc_info=True` is kept because the tests pin it.

## Target versions (checked 2026-12-05, all supported)

Python 3.13 (EOL 2029-10-31), NVDA minimum 2026.1, grpcio 1.86.0, protobuf 7.36.x, dengjen-tts-grpc 4.0.3.

## Follow-ups

- Port only with the new `download_infra` (`max_bytes`) and its updated repository tests (`gp_download_infra.py/tests/`), which fix the 3 resume failures above.
- Add the new files to the Kokoro cache keys in `.github/workflows/build_addon.yaml` and `nvda-compat-guard.yaml`.
- `tests_contract/conftest.py` mirrors `build_kokoro_config`; keep them aligned.
- Update `KOKORO_SIZE` with every re-pin.
- `BUSINESS_RULES.md` line numbers for this module are stale.
- `src/test/` is ruff-formatted but has 3 lint findings: RUF100 (`conftest.py`), SIM905 (`support.py`), ISC004 (`test_download.py`).
- Not tested: real wx and threads, TLS, the 325 MB download, a real NVDA install of the new code.

Independent re-check: `/code-modernization:modernize-verify dengjen-nvda gp_kokoro_download.py`.
