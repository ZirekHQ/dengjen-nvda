# audio_processing characterization tests

Run from the module folder (the one holding `pytest.ini`).

- New code in `src/main`: `python -m pytest`
- Legacy: set `IMPL_DIR` to the folder holding the legacy `audio_processing.py`, then
  `python -m pytest -m "not intended_change"`. All selected tests must pass.
- `python -m pytest -m intended_change` against legacy must fail every selected test.

A missing `audio_processing.py` is a usage error, never a skip.
Report the executed count; zero means nothing is proven.

To add a case, give literal input samples and literal output samples worked out
from the legacy arithmetic, and put the `RULE-NNN` id in the test name (`rule012_...`).
