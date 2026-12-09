# update_dengjen_tts.py characterization tests

- `test_update_dengjen_tts.py`: legacy behaviour to keep. Passes against legacy and new code.
- `test_update_dengjen_tts_changes.py`: approved changes (`intended_change`).

`IMPL_DIR` selects the implementation (default `../main`). A missing script fails the run.
Run from the repo root, with `M=modernized/dengjen-nvda/update_dengjen_tts.py`:

    PYTHONDONTWRITEBYTECODE=1 uv run --isolated --python 3.13 --with pytest==9.2.0 \
        pytest -c $M/pytest.ini $M/src/test -p no:cacheprovider

Against legacy, add `IMPL_DIR=$PWD/legacy/dengjen-nvda` and `-m "not intended_change"`.

New case: put `rule074` or `rule075` in the test name, use the `install` or `github`
fixture, and write lock files with `lock_text`. Redirect and header tests use loopback
servers; the token in them is fake.
