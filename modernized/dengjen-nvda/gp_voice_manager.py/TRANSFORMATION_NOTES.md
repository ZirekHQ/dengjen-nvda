# Transformation notes: gp/voice_manager.py → Python 3.13 package

Legacy: `addon/globalPlugins/dengjen_tts_global_plugin/voice_manager.py` (634 lines) and `voice_manager_logic.py` (82 lines), commit 12f2533.
New: `src/main/` (8 files, 728 lines). The facade `voice_manager.py` keeps every name the plugin's package entry point imports (`DengjenVoiceManagerDialog`, `install_voice_from_local_file`).

Wording (approved 2026-12-07): the entry point is named without its file name. The rule trace matches source files by base name, so it also tied the engine's rules to this module.

## Result

- Tests: 273 passed, 0 failed (`test-results/junit.xml`). Run with `uv run --python 3.13 --with pytest pytest`. 134 run against legacy, 134 against new, 5 intended-change tests against new only.
- equivalence cases executed: 273 (pytest) and 12 scenario transcripts (`analysis/dengjen-nvda/equivalence/gp_voice_manager.py/`): 11 same, 1 differs.
- The 1 difference is C06 (local install): the new code passes `confirm_replace` to the installer (RULE-062). Approved by the user on 2026-12-07 and recorded in `cases.json`.
- Canary: `remove_enabled=len(voices) >= 2` → `>= 1` in `voice_manager_logic.py` → 2 tests failed (`test_rule069_installed_list_state_voice_count_thresholds[new-1-True-False]`, `test_rule069_update_one_voice_disables_remove_keeps_buttons[new]`). Restored; file identical to backup.
- Equivalence is executed, not trace-based: legacy ran here against fake NVDA, wx, `winsound` and `miniaudio` modules, with `gui.messageBox` scripted. No real wx, network or engine.
- `tests_gui/` in the Windows VM (2026-12-07, base 12f2533, logs in `analysis/dengjen-nvda/equivalence/gp_voice_manager.py/tests_gui/`): legacy 120 passed. With the new voice manager, `voice_download` and `download_infra` packages: **74 passed, 5 failed, 41 errors**, all because tests reach names through `voice_manager.<name>` that now live in submodules.
- Diagnostic only, not a pass: with a throwaway shim forwarding those patches to the submodules, 119 passed, 1 failed. `test_success_calls_on_installed_with_the_voice_key` fakes the installer without `confirm_replace` (RULE-062, C06). `test_failure_shows_an_error_and_skips_on_installed` passes for the wrong reason: its fake raises `TypeError` before `ValueError`.
- Mask in the runner: the random name of the temp folder in `play_remote_mp3` is written as `<TMPDIR>`. It hides nothing else.

## Mapping

| Legacy lines | New | Behavior |
|---|---|---|
| `voice_manager.py` 46–98 | `voice_manager_local_install.py` | file dialog, archive install, messages |
| 101–297 | `voice_manager_installed_panel.py` | Installed page, removal (RULE-069), model card, Sonata import |
| 299–500 | `voice_manager_online_panel.py` | Download page, preview, downloads |
| 503–564 | `voice_manager_kokoro_panel.py` | Kokoro and Japanese dictionary |
| 567–624 | `voice_manager_dialog.py` | notebook dialog |
| 627–634 | `voice_manager_preview.py` | `play_remote_mp3` |
| `voice_manager_logic.py` 1–82 | `voice_manager_logic.py` | wx-free decisions (RULE-069, RULE-064) |
| imports | `voice_manager.py` | facade |

## Deliberate deviations (approved at the plan gate)

- RULE-062: `_process_voice_archive` passes `confirm_replace`, a YES/NO box "Voice {voice} is already installed. Replace it?". A declined replacement is a silent cancel (no error box, no `on_installed`). Without it the new installer raises `ReplaceDeclinedError` on every MeloTTS reinstall. The caption "Replace voice?" and parent are my choice; the tests do not pin them.
- Review hardening: `set_voices`, `populate_list` (Download panel), `_on_preview_done` and the Kokoro `populate_list` return when the panel was already destroyed, so a queued `wx.CallAfter` does not raise after the dialog closes. Not pinned by a test; legacy would raise.

## Kept as in legacy on purpose

- RULE-069 suspected defects: saved settings survive removal; the two-voice limit applies only while a Dengjen synth is active; no containment check on `rmtree`.
- `is_active_voice` matches the synth name exactly, `installed_list_state` by substring `"dengjen"`.
- `synth.terminate(); synth.__init__()` reload.
- The log text `Failed to retreive voices list` (typo) because a test pins it.

## Not migrated

- `InstalledDengjenVoicesPanel._get_installed_voice_name` (a one-line wrapper); the column uses `logic.installed_voice_display_name` directly.
- Redundant `exc_info=True` on `log.exception` calls.
- The planned `removal_decision` function: `is_active_voice` already is the decision.

## Open choices for a person

- RULE-069: delete saved settings on removal? Apply the two-voice limit when another synth is active? Add a containment check on `rmtree` (RULE-057 style)? All three are left open.
- Folder name: this folder is `gp_voice_manager.py` to match its siblings; the brief says `gp-voice_manager.py`. If the pane does not tick the module, rename.
- Brief Phase 2 entry criterion "a real Kokoro install and a real fast-variant download succeed on Windows": logs exist under `analysis/dengjen-nvda/phase2-entry/`; I did not read them.

## Follow-ups

- Architecture review, items not applied (MEDIUM/LOW):
  - `wx.CallAfter(self.voices_list.SetFocus)` in `_on_downloaded` can still hit a destroyed list (wx method, not guardable without changing the pinned call).
  - Move `addonHandler.initTranslation()` below the imports to drop the `# noqa: E402` in 5 files.
  - Pass an `on_voices_changed` callback into the panels instead of the dynamically attached `notebookCtrl._invalidate_pages_voice_cache` and `self.Parent`.
  - `threading.Event` used as a plain flag; use `bool`.
  - Type hints: `Any` in `voice_manager_logic.py`, untyped handlers and `event` parameters; define a `Protocol` for the voice shape.
  - Narrow `except Exception` in `_remove_voice_directory` to `OSError`.
  - Extract `describe_error(exc)` (`str(exc) or type(exc).__name__`, used twice).
  - `log.exception(..., exc_info=(type(exc), exc, exc.__traceback__))` → `log.error(..., exc_info=exc)`.
  - Keep a reference to the online panel instead of `DOWNLOAD_PAGE_INDEX`.
  - Kokoro: unused `force_online` parameter; bare `StopIteration` if the catalog is missing.
  - `slots=True` on the dataclasses; fold `voice_manager_preview.py` into the online panel; drop the unrelated `DengjenGrpcBackend` re-export from the facade if nothing needs it.
  - `install_voice_from_local_file` could take a `parent`.
- Test change approved by the user on 2026-12-07 and kept in `tests_gui/test_voice_manager_dialog.py` of this folder: patches target the submodules that use each name, both installer fakes accept `confirm_replace`, assertions unchanged (one names the new module). Result: 120 passed. It replaces the repo's `tests_gui/` file when the new package replaces the legacy one.
- Windows: test removal with the voice active in the VM.
- Typo in the log text above, once a test may change.

## Architecture review

Reviewed by the architecture-critic (sonnet), read-only. One HIGH finding (destroyed-widget guard on `CallAfter` targets), applied except for the `SetFocus` target. Cognitive complexity estimated under 15 for every function (worst about 6); not measured with a tool. The 8-file split is judged mostly justified; the `voice_manager_logic.py` seam is the useful one.

## Side by side: RULE-069 removal flow

Legacy `on_remove_voice` (`voice_manager.py:208-248`) nests the delete, its error box and the refresh inside the confirmation branch. New `on_remove_voice` keeps the checks (nothing selected, active voice, confirmation) and hands the delete to `_remove_voice_directory`, which returns early on failure. Same messages, same order, same refresh with the synth reload; C03 transcripts are identical.
