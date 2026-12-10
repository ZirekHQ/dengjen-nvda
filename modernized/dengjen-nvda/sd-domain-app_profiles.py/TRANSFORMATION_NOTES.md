# Transformation notes: sd/domain/app_profiles.py → Python 3.13

Source: `addon/synthDrivers/dengjen_neural_voices/domain/app_profiles.py` at 12f2533
(231 lines). Brief Phase 3. Rule: RULE-037.

Target versions (brief, checked 2026-12-05, supported): Python 3.13; NVDA minimum
2026.1, newest 2026.3.2. Tests ran on Python 3.13.7, pytest 9.2.0, configobj 5.0.9.

## Structure

| File under `src/main/` | Holds |
| --- | --- |
| `domain/app_profiles.py` | Name checks, filtering, clamping, applying |
| `ports/profile_store.py` | `ProfileStore` protocol |
| `adapters/nvda/profile_store.py` | All use of NVDA config and its private members; `app_profile_manager` |

## Mapping

| Behaviour | Legacy lines | Target |
| --- | --- | --- |
| Config schema and start-up | 13-22, 84-95 | adapter 17-38, 145-150 |
| Name check | 25-26 | domain 16-17 |
| Filtering stored data | 29-36 | domain 20-25, adapter 68-71 |
| Per-app schema | 103-119 | adapter 53-65 |
| Lookup | 121-127 | domain 56-58, adapter 152-158 |
| Save, remove a setting | 39-52, 129-145 | domain 60-63, adapter 74-103, 177-188 |
| Delete | 55-78, 147-166 | domain 65-68, adapter 106-142, 190-196 |
| List | 168-177 | domain 70-75, adapter 160-175 |
| Apply (RULE-037) | 179-219 | domain 28-47, 77-87 |
| Apply for an app | 221-228 | domain 89-93 |

## Deliberate deviations

- **Approved change (2026-12-08):** looking up an app with no saved profile no longer
  adds it to the profile list. The old lookup registered the app in the section's
  schema, and NVDA's `items()` also walks the schema.
- **Internal side effect of that change:** the lookup of an unsaved app adds no schema
  entry. The store remembers the name and adds the entry at the first listing or
  lookup that finds the app saved, so returned values match the old code. Fresh input
  F16 records the schema keys and still differs on its first two lines. The user
  accepted that difference on 2026-12-09. The real-NVDA probe
  `tests_e2e/test_app_profiles.py` passed (6 tests) with the same values.
- The shared manager moved from the domain module to the NVDA adapter, so the domain
  imports no adapter.
- **Approved change (2026-12-10):** the store logs each config error it hides (delete,
  mark dirty, read the update section) at debug level with the traceback. The result
  does not change.
- **Shipped in #403, approved by the user (austek) on 2026-12-10:** applying a profile whose voice the
  synth does not list skips the voice, and the numbers still apply. Since 2026-12-10
  the skip logs at debug. A synth `ValueError` raised while setting a number is logged
  with `exception` and applying returns False; the old code logged it at debug as a bad
  number and went on. The pack copy now matches the shipped code.
- Outside this module, approved on 2026-12-10: the global plugin's profile switcher
  resets its baseline when NVDA loads another synth object, so it no longer restores
  values from the previous synth.

## Kept on purpose (user decision, 2026-12-08)

- An error partway through applying leaves earlier settings changed and returns False.
- Applying returns True even when every number is invalid.
- Applying an empty profile returns False.
- Delete hides config errors; deleting an unknown app still writes to the config.
- A stored out-of-range value raises on lookup; listing first returns it unchecked.
- Saving an out-of-range value raises and keeps the settings saved before it.
- A stored name with capital letters is never found.

## Not migrated

- The separate `exe != "__many__"` test: the `__` prefix check covers it.
- The 14 tests of the old module in the repository used private helpers. The tests in
  `src/test/` replace them.

## Evidence

All runs in the Windows 10 VM. NVDA's config is a fake modelled on the 2026.1 source.

- Equivalence cases executed: 10 old/new cases, 9 same, 1 different
  (`lookup-unsaved-app`, the approved change; accepted by the user on 2026-12-08).
- New code: 183 tests passed. Old code: 180 passed; the 3 `intended_change` tests fail.
- Re-run on 2026-12-10 (Linux, same fakes): new code 189 passed; old code 176 passed,
  and the 13 `intended_change` tests fail.
- The lookup-before-save test failed on the code before the fix and passed on the old
  code. The delete test passed on both.
- Canary: upper clamp 100 → 99 → 10 tests failed.
- Canary: lookup of an unsaved app not remembered → 1 tests failed.
- Fresh inputs after the fix: 13 of 14 same; F16 differs in schema keys only.
- The two repository runs below predate the fix and were not repeated.
- Repository `tests/`: old 1291 passed, 29 skipped; new 1277 passed, 31 skipped
  (14 old tests removed; 2 translation checks skip the 2 new files).
- Repository `tests_gui/`: new 120 passed. No old-code run: the scratch copy already
  had the new import path.
- `src/test/conftest.py` was reformatted after the last run (line wrapping only).
- Not proven: real NVDA, saving to disk, NVDA 2026.3.2 at run time.

## Architecture review (independent, 2026-12-08)

No high-severity findings; no overfitting found. Open:

- Medium: callers and GUI tests must import the shared manager from the adapter.
- Medium: the test fake's profile switch does not read the old sections as NVDA's
  does, which hides schema changes made at switch time.
- Low: the `isSet` fallback in the adapter serves only dict test doubles, and one
  fallback test pins behaviour that real NVDA no longer reaches.
- Low: `get_profile` and `list_profiles` could be typed `dict[str, Any]`.

Second review (2026-12-08), of the lookup-before-save fix: no high or medium
findings; no overfitting found. Open:

- Low: if code outside the store reads the whole add-on section between the save and
  the next listing or lookup, NVDA caches the app without the schema and its values
  stay unvalidated. The review found no such caller in the add-on; NVDA itself was not
  searched.
- Low: no test pins lookup, list while unsaved, activate, list.

## Follow-ups

- Porting PR: change the import of `app_profile_manager` in the global plugin, the
  profile dialog and the two GUI test files; replace the old module test.
- ruff reports TRY004 in `src/test/support.py`: the fake raises `ValueError` because
  NVDA does. Decide at porting time.
- Global plugin module: an empty baseline must count as restored.
- Phase 3 hand check in real NVDA: save, apply and delete a profile; open the dialog
  after switching applications and confirm no empty entries appear.

## Side by side: lookup (legacy left, adapter `read` right)

```
    def get_profile(self, exe_name: str) -> dict:                |    def read(self, app: str) -> Mapping[str, Any]:
        exe = exe_name.lower()                                   |        section = _profiles_section()
        if not _is_valid_exe(exe):                               |        if _is_unsaved(section, app):
            return {}                                            |            self._awaiting_spec.add(app)
        section = self._profiles_section()                       |            return {}
        self._ensure_section_spec(section, exe)                  |        _ensure_spec(section, app)
        return _extract_profile_data(section[exe]) if exe in section else {}  |        return _as_mapping(section[app]) if app in section else {}
```
