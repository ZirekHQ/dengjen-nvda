# gp/profile_dialog characterization tests

Real wxPython, Windows only. NVDA is stubbed. Every test runs twice: `[legacy]` loads
`legacy/dengjen-nvda/addon/globalPlugins/dengjen_tts_global_plugin/profile_dialog.py`, `[new]` loads
`src/main/profile_dialog.py`. A missing implementation or missing wx fails, never skips.

Run from `modernized/dengjen-nvda/gp-profile_dialog.py` (needs Python 3.13, pytest, wxPython):

    python -m pytest -k "legacy and not intended_change"   # oracle, all pass
    python -m pytest -k legacy -m intended_change          # all fail, by design
    python -m pytest -k new                                # all pass

`-k` selects the implementation because no test name contains "legacy" or "new"; keep it that way.

Overrides: `PROFILE_DIALOG_IMPL` (folder of the new code), `PROFILE_DIALOG_LEGACY` (the legacy
`addon` folder, for a copy made without the `legacy/` symlink).

`equivalence cases executed: N` counts passed tests; zero means nothing was proven.

## What the implementation provides

`profile_dialog.py` with `DengjenEditProfileDialog(parent, exe_name="", profile=None)`,
`DengjenAppProfileDialog()`, the controls the tests read, and `get_result()`. It imports
`app_profile_manager` from `dengjen_neural_voices.adapters.nvda.profile_store`. `components` and
`sized_controls` come from the legacy folder; `const` and `domain.voice_metadata` are the real
legacy synth modules, with `globalVars.appArgs.configPath` pointing at a temporary folder.

## Adding a case

Take the `env` fixture. Seed `env.use_dengjen_voices(...)`, `env.box_result` or folders under
`env.piper_dir` / `env.kokoro_dir`; open `env.edit_dialog(...)` or `env.list_dialog(...)`; drive it
with `fill`, `press_ok`, `click`, `submit`; assert on controls, `env.boxes` and `env.manager`.
Put `rule039` in the name. New behaviour goes in `test_intended_changes.py`.

Never call `ShowModal()`. Do not call private methods of the module under test.
