# update_grpc_protos.py characterization tests

- `test_update_grpc_protos.py`: legacy behaviour to keep, with a stubbed protoc.
- `test_update_grpc_protos_real_protoc.py`: the same, with the real `grpc_tools.protoc` and the
  `.proto` and stubs committed in `legacy/dengjen-nvda`. Fails when either is missing.
- `test_update_grpc_protos_changes.py`: approved changes (`intended_change`).
- `test_update_grpc_protos_publish.py`: all-or-nothing publish and root staging (`intended_change`).
  Faults are injected through `pathlib.Path.replace`.

`IMPL_DIR` selects the implementation (default `../main`). A missing script fails the run.
`update_dengjen_tts.py` comes from `IMPL_DIR` when present, else from the sibling module.
Run this directory on its own: `support` and `conftest` share names with the sibling's tests.
Run from the repo root, with `M=modernized/dengjen-nvda/update_grpc_protos.py`:

    PYTHONDONTWRITEBYTECODE=1 uv run --no-project --isolated --python 3.13 --with pytest==9.2.0 \
        --with grpcio-tools==1.85.4 pytest -c $M/pytest.ini $M/src/test -p no:cacheprovider

Against legacy, copy `update_grpc_protos.py` and `update_dengjen_tts.py` into a scratch
directory, set `IMPL_DIR` to it and add `-m "not intended_change"`.

The committed gRPC stub records grpcio-tools 1.85.1. The real-protoc test expects that one
version line to read 1.85.4 and everything else to match.

New case: put `rule077` in the test name and use the `repo` fixture (`serve`, `protoc`,
`pin`, `grpc_tools`) or `real_repo`. Stub only `_get`, `subprocess.run` and
`importlib.util.find_spec`. Tests are offline.
