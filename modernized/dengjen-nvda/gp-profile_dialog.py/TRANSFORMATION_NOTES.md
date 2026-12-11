# Transformation notes: gp/profile_dialog.py → Python 3.13

Source: `addon/globalPlugins/dengjen_tts_global_plugin/profile_dialog.py` at 12f2533
(262 lines; unchanged on `origin/main` at 3f98a50). Brief Phase 3. Rule: RULE-039,
marked `wrong` in review; the four changes below are its resolution.

Target versions (brief, checked 2026-12-05, supported): Python 3.13; NVDA minimum
2026.1, newest 2026.3.2. Tests ran on Python 3.13.7 with real wxPython in the Windows
VM. NVDA and the profile store were faked: nothing here ran inside NVDA.

## Structure

| File under `src/main/` | Holds |
| --- | --- |
| `profile_dialog.py` | The two wx dialogs, message boxes, calls to the profile store |
| `profile_dialog_logic.py` | Name rules, number parsing, voice choices, folder scan; no wx |

## Mapping

| Behaviour | Legacy lines | Target (`dialog` / `logic`) |
| --- | --- | --- |
| Voice list from synth or disk | 32-51 | dialog 40-49; logic 45-71 |
| Edit form and prefill | 54-108 | dialog 63-102; logic 35-42 |
| OK and Cancel | 110-119 | dialog 104-112 |
| Number input | 121-128 | logic 26-32 |
| Name check and result | 130-153 | dialog 114-139; logic 17-23 |
| List window and buttons | 156-206 | dialog 142-189 |
| List rows and selection | 208-218 | dialog 191-200 |
| Add, edit, rename | 220-246 | dialog 202-236; logic 74-80 |
| Delete | 248-262 | dialog 238-250 |

## Deliberate deviations

Approved in the plan (2026-12-08) and accepted again by the user on 2026-12-09, with
items 3 and 4 changed as written below:

1. A name starting `__` shows "The application name cannot start with two underscores."
   and the dialog stays open. The old code deleted the old profile and saved nothing.
2. A rename keeps `variant` and `speaker`. On a rename onto an existing name that the
   user confirms (item 5), the renamed profile's values replace the target's.
3. A saved voice that is not in the list stays listed (at the end) and selected, shown
   as `<voice> (not installed)`. Saving keeps the plain voice id.
4. Without the Dengjen synth, only folders the driver would load are listed (valid
   `voice.json` or a `lang-name-quality` name, not `*.importing`). The scan only reads;
   it never writes a `voice.json` (`voice_metadata.read`).

Approved by the user on 2026-12-10 (review follow-ups):

5. Add or rename onto another existing name asks first. "No" changes nothing and keeps
   the edit dialog's values unsaved; "Yes" merges as before. A rename that changes only
   the letter case does not ask. The rename saves the new name first and deletes the
   old one after, so a failed save loses nothing.
6. Rate, volume or pitch that is not empty or a whole number shows an error and the
   dialog stays open. The old code saved such a field as empty.

Also:

- The dialog imports `app_profile_manager` from `adapters/nvda/profile_store`.
- The edit dialog reads the voice list once, before building the controls.
- The test harness loads the legacy synth package for the old code and the shipped one
  (`addon/synthDrivers/dengjen_neural_voices`, or `PROFILE_DIALOG_SYNTH`) for the new
  code, so the new run uses the shipped `voice_metadata.read` and `STAGING_SUFFIX`.

## Not migrated

Nothing. The private helpers `_get_installed_voice_ids` and `_parse_int` are replaced
by public functions in `profile_dialog_logic`.

## Proof

- Tests (2026-12-10, Windows VM, real wxPython): 236 passed, 36 failed. The new code
  passes all 136. The old code passes 100; the 36 failures are exactly the
  `intended_change` tests, which all fail on the old code.
- The merge and number characterization tests that pinned the old behavior were
  replaced by `intended_change` tests for approved items 3 and 4. Three tests that
  also pass on the old code moved from `test_intended_changes.py` to the
  characterization modules.
- Canary (2026-12-08): upper limit in `parse_percent` 100 → 99 → 10 tests failed.
- Old/new comparison (2026-12-10): 19 cases, 10 same, 9 differ, 0 missing; self-check
  passed. The user (austek) approved `reserved-name`, `rename-variant`,
  `unlisted-voice` and `disk-odd-folders` on 2026-12-09. `numbers`,
  `add-onto-existing`, `add-onto-existing-yes`, `rename-onto-existing` and
  `rename-plain` (call order only) come from follow-up items 5 and 6; the user
  approved them on 2026-12-10. Fresh inputs F02, F08, F12 and F19 differ for the same
  reasons and are approved the same way. `compare.py` reports PROVEN.
  Files: `analysis/dengjen-nvda/equivalence/gp-profile_dialog.py/`.

Harness changes after the first old-code run: a dialog accept or cancel is now detected
by the dialog hiding (a modeless wx dialog gets no return code). After the review, one
test was added (`unreadable_voice_folder_stays_listed`) with a `logHandler` stub.

## Side by side: OK button (legacy 139-150, new 114-128)

```
self._exe_name = exe                          | if is_reserved_app_name(name):
voice_idx = self.voice_choice.GetSelection()  |     _show_error(_("The application name cannot ..."), self)
choices = [""] + self._voice_ids              |     return
voice = choices[voice_idx] if ... else ""     | self._exe_name = name
self._profile = {"voice": voice or None, ...} | self._profile = self._entered_settings()
event.Skip()                                  | event.Skip()
```

## Architecture review

No overfitting and no HIGH findings (static review; it ran no tests).

| Severity | Finding | Result |
| --- | --- | --- |
| Medium | `xgettext` lost the translator comment | Fixed and checked with `xgettext` |
| Low | An unreadable voice folder stopped the editor from opening | Fixed: listed and logged |
| Low | The saved voice was derived twice | Fixed |
| Low | Voice-folder rule copied from the driver | Follow-up |
| Low | `__` name rule copied from the profile store | Follow-up |

The two code fixes came after the review and had no second independent review.

## Follow-ups for the porting PR

- Land with or after the `sd/domain/app_profiles.py` rewrite, which provides
  `adapters/nvda/profile_store`.
- Update `tests_gui/test_profile_dialog.py`: it uses the removed private helpers.
- Add Linux tests under `tests/` for `profile_dialog_logic` (AGENTS.md).
- Add the new message to the translation template (`scons pot`).
- Give the `__` rule one public function in `domain/app_profiles`. Done for
  `.importing`: the scan uses `voice_migration.STAGING_SUFFIX`.
- Done: add or rename onto an existing name asks first (item 5).
