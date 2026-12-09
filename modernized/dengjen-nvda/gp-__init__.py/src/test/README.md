# gp/__init__ characterization tests (RULE-038, RULE-040, RULE-041)

NVDA, wx and the sibling modules are fakes, so the suite runs on Linux and Windows with
Python 3.13 and pytest. `language_offer_logic.py` and `apply_profile_dict` are the real legacy code.
A missing source fails, never skips.

`GP_INIT_TARGET` picks the code under test: `new` (default, `src/main/`) or `old`
(`legacy/dengjen-nvda/addon/globalPlugins/dengjen_tts_global_plugin/__init__.py`).

Run from `modernized/dengjen-nvda/gp-__init__.py`:

    export PYTHONDONTWRITEBYTECODE=1
    GP_INIT_TARGET=old uv run --no-project --python 3.13 --with pytest pytest -p no:cacheprovider -m "not intended_change"   # all pass
    GP_INIT_TARGET=old uv run --no-project --python 3.13 --with pytest pytest -p no:cacheprovider -m intended_change         # all fail, by design
    uv run --no-project --python 3.13 --with pytest pytest -p no:cacheprovider                                             # new: all pass

On Windows PowerShell, set `$env:PYTHONDONTWRITEBYTECODE=1` and `$env:GP_INIT_TARGET="old"` first.

Overrides: `GP_INIT_IMPL_DIR` (folder of the new package), `GP_INIT_LEGACY` (the legacy `addon` folder).
`equivalence cases executed: N` counts passed tests; zero means nothing was proven.

## What the implementation provides

The package `dengjen_tts_global_plugin` with `__init__.py` exporting `GlobalPlugin`, `ADDON_LABEL`
and the six names in `__all__`.

- Every module that calls `_()` calls `addonHandler.initTranslation()`: the fake, like NVDA,
  installs `_` into the calling module only.
- The startup callback is a bound method or module function that something keeps alive: the fake
  `core.postNvdaStartup` holds weak references, as NVDA does.
- `app_profile_manager` comes from `dengjen_neural_voices.adapters.nvda.profile_store`.
- `download_infra`, `voice_download`, `voice_manager`, `profile_dialog` and `feedback` are stubbed.

## Adding a case

Take the `env` fixture (`load_env(secure=True)` for secure screens). Seed `env.installed`,
`env.catalog`, `env.nvda_language`, `env.config`, `env.profile_manager.profiles`, `env.use_synth()`.
Drive `env.plugin()`, `env.run_voice_check()`, `env.offer_check()`, `env.answer(retval)`,
`env.focus(plugin, app_name)` or a menu's `choose(item)`. Assert on `env.modals`, `env.spoken`,
`env.synth`, `env.log`. Put `rule0NN` in the name. Do not touch private names of the plugin.
