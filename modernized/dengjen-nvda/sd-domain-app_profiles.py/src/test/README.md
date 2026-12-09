# app_profiles characterization tests

Run from the module folder (the one holding `pytest.ini`). Needs Python 3.13,
pytest and the real `configobj` package (`pip install configobj==5.0.9`).

- New code: `python -m pytest` (`IMPL_DIR` defaults to `src/main`).
- Legacy: copy `addon/synthDrivers/dengjen_neural_voices/domain` to a scratch
  folder named `domain` and set `IMPL_DIR` to it. Never point `IMPL_DIR` into
  `legacy/`. `python -m pytest -m "not intended_change"` must pass every selected
  test, and `python -m pytest -m intended_change` must fail every selected test.

Approved change: looking up an app that has no saved profile no longer adds it to
the profile list.

A missing file or package is a usage error, never a skip. Report the executed
count; zero means nothing is proven.

## What the implementation provides

`IMPL_DIR` is mounted as the package `dengjen_neural_voices`, so relative imports
work. Package `__init__.py` files are not executed.

| File under `IMPL_DIR` | Must expose |
| --- | --- |
| `domain/app_profiles.py` | `AppProfileManager` |
| `ports/profile_store.py` | the storage Protocol (names are free) |
| `adapters/nvda/profile_store.py` | `app_profile_manager`, an instance of exactly that `AppProfileManager` |

Tests use only `app_profile_manager` and its methods `get_profile`,
`set_profile`, `delete_profile`, `list_profiles`, `apply_profile_dict` and
`apply_for_exe`.

- Importing the adapter constructs the manager, which installs the configspec and
  logs (not raises) a start-up failure.
- Import `config` as a module (`import config`) and read `config.conf` at call
  time. Tests replace `config.conf` before and after the import.
- Log through `from logHandler import log`.
- `config` and `logHandler` are the only NVDA modules stubbed.

A file `IMPL_DIR/app_profiles.py` selects the legacy layout instead, where the one
module holds both names.

## Adding a case

Give literal inputs and literal expected values read from the legacy code, and put
`rule037` in the test name. `support.py` holds a model of NVDA's `ConfigManager`
and `AggregatedSection` (`nvda` fixture) and a dict-only config (`plain` fixture).
