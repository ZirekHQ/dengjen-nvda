# tts_system characterization tests

Run from the module folder (the one holding `pytest.ini`).

- `IMPL_DIR`: folder holding `tts_system.py`. Default `src/main`.
- `DEPS_DIR`: the `dengjen_neural_voices` package folder holding the dependencies.
  Default is the legacy package in the repo. Set it when running from a copy.

Runs:

- New code: `python -m pytest`
- Legacy: set `IMPL_DIR` to `<DEPS_DIR>/domain`, then
  `python -m pytest -m "not intended_change"`. All selected tests must pass.
- Legacy: `python -m pytest -m intended_change` must fail every selected test.

A missing `tts_system.py` or dependency is a usage error, never a skip.
Report the executed count; zero means nothing is proven.

To add a case, give literal inputs and literal expected values read from the legacy
code, and put the `RULE-NNN` id in the test name (`rule035_...`). Use only public
names. Order threads with `FakeBackend.gate` and timeouts, never sleeps.
