# Transformation notes: the global plugin package module

Source: the package module of `addon/globalPlugins/dengjen_tts_global_plugin/` at 12f2533 (336
lines, identical on `origin/main` at 3f98a50). Target: `src/main/`, Python 3.13, NVDA
2026.1 to 2026.3.2 (brief, checked 2026-12-05, supported).

## How equivalence was proven

The old file ran here, on Linux with Python 3.13.15. NVDA, wx, the synth driver package
and the sibling modules were faked. `language_offer_logic.py` and `apply_profile_dict`
were the real ones. Only the two e2e tests below ran inside a real NVDA.

- Module tests, new code: 88 passed.
- Module tests, old code: 82 passed, 6 failed. The 6 are the intended changes.
- Old and new traces: 27 cases, 24 same, 3 differ, 0 missing. Self-check passed. No masks.
  The 3 differences are `reload-no-synth`, `focus-empty-baseline` and
  `focus-synth-changes` (see deviations). The user approved the first two on 2026-12-09
  (`approvedDifference` in `cases.json`). The third follows the behavior the user approved
  on 2026-12-10 and still needs its `approvedDifference`.
- Canary: see the verification run of 2026-12-10 (`canary/gp-__init__.py/`).
- Windows 10 VM, Python 3.13.7: module tests 86 passed. Repository `tests_gui/` with
  real wx: 98 passed, run on `origin/main` plus this module, the `app_profiles` rewrite
  and the profile dialog rewrite, with `src/test_gui/test_global_plugin.py` replacing the
  old file. `tests_gui/test_profile_dialog.py` was left out: it uses helpers the profile
  dialog rewrite removed.
- Same VM, real NVDA: `tests_e2e/test_voice_manager.py`, install on restart and the
  first-run prompt, 2 passed (10 deselected).

Evidence: `analysis/dengjen-nvda/equivalence/gp-__init__.py/`.

## Mapping

| Behaviour | Legacy lines | New file:lines |
|---|---|---|
| Path bootstrap, package exports | 1-47 | package module `:1-48` |
| Add-on label, Dengjen synth lookup | 53-60 | package module `:56-63` |
| Inert plugin on secure screens | 63-70 | package module `:83-92` |
| Plugin set-up, startup hook | 77-103 | package module `:93-111` |
| Tray and preferences entries | 80-97, 105-125 | `tray_menu.py:14-78` |
| Open voice manager, app profiles, feedback | 127-136, 243-248 | package module `:113-128` |
| Delayed voice check | 138-152 | `voice_prompts.py:54-77` |
| Language offer (RULE-041) | 154-202 | `voice_prompts.py:27-43, 78-115` |
| First-run prompt (RULE-040) | 204-233 | `voice_prompts.py:116-134` |
| Reload synth after install (RULE-040) | 235-241 | `voice_prompts.py:135-141` |
| Night mode | 250-266 | package module `:71-80, 130-137` |
| Profile switching (RULE-038) | 268-293 | `app_profile_switcher.py:7-46` |
| Focus event | 295-306 | package module `:66-68, 139-148` |
| Terminate, menu removal | 308-336 | package module `:150-158`, `tray_menu.py:64-69, 79-92`, `voice_prompts.py:57-60` |

## Deliberate deviations

| Change | Why |
|---|---|
| An empty baseline counts as restored. Old code called `apply_profile_dict({})`, which returns False, and then never applied another profile. | RULE-038, reviewed "wrong"; Q24. |
| With no current synthesizer, the reload after a local install does nothing. Old code raised `AttributeError`. | RULE-040, reviewed "wrong"; Q26. |
| A baseline belongs to the synthesizer it was read from. A new synthesizer object starts with an empty baseline and gets the focused application's profile at once. Old code restored the old synthesizer's values onto the new one. | RULE-038; approved by the user on 2026-12-10. |
| `app_profile_manager` comes from `adapters/nvda/profile_store`. | The `app_profiles` rewrite moved it. This module must land with or after that one. |
| One file became four: plugin, profile switcher, voice prompts, tray menu. | One reason to change per file. |
| `DengjenConfig`, `install_voice_from_local_file`, `wx` and `languageHandler` are no longer package attributes; the plugin lost `itemHandle`, `profileItemHandle` and `feedbackMenuHandle`. | No production code uses them. |
| The profile manager is imported when the plugin loads, not at the first focus change. | A wrong landing order fails at load instead of silently at each focus change. The profile dialog already imports it at load. |

## Kept as it was

- A setting whose old value was `None` is not restored.
- An exception during focus handling leaves the previous application as the last one.
- Errors from listing voices or opening the voice manager are not caught.
- Night mode announces the value read back from the synthesizer.
- The reload calls `synth.__init__()` on the live object.

## Not migrated

Nothing was dropped. The module has no dead code.

## Not covered by any test

Errors from `timer.Stop()` and from the synth reload propagate to the caller.

## Follow-ups

- Porting PR: replace `tests_gui/test_global_plugin.py` with `src/test_gui/`. The private
  names the old file uses no longer exist. The new file also reaches into private members
  of `VoicePrompts`, and leaves focus handling to the module tests.
- Porting PR: update the docstring in `tests_e2e/test_voice_manager.py:50-55`, which
  names removed functions.
- Porting PR: add Linux tests under `tests/` for the three new modules (repo rule).
- Run `scons pot`: strings are unchanged but moved to other files.
- Phase 3 exit: check app profiles by hand in a real NVDA. Still open.

## Side by side: RULE-038 profile switching

```
diff -y --width=160 <(sed -n '268,293p' <legacy package module>) <(sed -n '12,46p' src/main/app_profile_switcher.py)
```

| Legacy | New |
|---|---|
| `if self._active_profile_overrides is None: return True` then `apply_profile_dict(overrides)` | `if self._baseline and not self._profiles.apply_profile_dict(self._baseline, synth): return False` |
| `{k: getattr(synth, k, None) for k in profile if hasattr(synth, k) and ... is not None}` | `_current_settings(profile, synth)` |
| Caller records the application from the boolean result | `focus()` records it itself |

## Architecture review

Independent read-only review: no HIGH findings, no behaviour difference beyond the two
intended ones, no overfitting to tests.

| Severity | Finding | Outcome |
|---|---|---|
| Medium | The lazy profile-store import had a false comment and could hide a wrong landing order. | Fixed. Tests, canary, comparison and VM runs repeated. |
| Low | Notes gave the wrong reason for replacing the GUI test and omitted removed names. | Fixed above. |
| Low | The canary run had no saved log. | Fixed: `canary.test-output.txt`. |
| Low | Docstrings cite rule IDs that repo contributors cannot look up. | Open: the transform step asks for them. Drop them in the porting PR. |
| Low | `tray_menu._destroy` takes the menu name as a string. | Open. |
