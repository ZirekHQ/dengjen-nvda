# voice_migration characterization tests

Run from the module folder (the one holding `pytest.ini`). Stdlib and pytest only.

- `IMPL_DIR`: folder holding `voice_migration.py`. Default `src/main`.

Runs:

- New code: `python -m pytest`
- Legacy: set `IMPL_DIR` to
  `<repo>/legacy/dengjen-nvda/addon/synthDrivers/dengjen_neural_voices`, then
  `python -m pytest -m "not intended_change"`. All selected tests must pass.
- Legacy: `python -m pytest -m intended_change` must fail every selected test.

A missing `voice_migration.py` is a usage error, never a skip.
Report the executed count; zero means nothing is proven.

Faults are injected by patching `os.rename`, `os.rmdir`, `shutil.copytree` and
`shutil.rmtree`, so the module must reach them through `os` and `shutil`
(`Path.rename` and `Path.rmdir` qualify; `os.replace` and `from shutil import` do not).

To add a case, give literal inputs and literal expected values read from the legacy
code, and put `rule070` or `rule071` in the test name. Use only public names.
