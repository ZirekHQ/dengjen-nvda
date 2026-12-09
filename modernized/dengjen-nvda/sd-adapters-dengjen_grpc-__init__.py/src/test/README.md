# dengjen_grpc adapter characterization tests

Run from the module folder (the one holding `pytest.ini`). pytest only; every collaborator
(globalVars, logHandler, gui, wx, grpc, psutil, aio, subprocess.Popen, ctypes.WinDLL, secrets)
is a hand-written fake in `support.py`. No MagicMock, no real process, no network.

## Environment

- `IMPL_DIR`: folder holding the `__init__.py` under test and its `auth.py`. Default `src/main`.
  Point it at a scratch copy of the legacy `adapters/dengjen_grpc` folder, never at `legacy/`.
- `CHARACTERIZE=legacy|target`: required. Anything else is a usage error.
  - `legacy`: runs everything except `target_only`.
  - `target`: runs everything except `legacy_only`.
  - Zero selected tests is a usage error, never a green run.
- The summary prints `equivalence cases executed: N of M selected`. Zero means nothing is proven.

```
IMPL_DIR=<scratch copy>/addon/synthDrivers/dengjen_neural_voices/adapters/dengjen_grpc \
CHARACTERIZE=legacy python -B -m pytest
```

## RULE-049 groups

The reviewer marked the legacy RULE-049 wrong. `test_rule049_legacy_*` (`legacy_only`) document
what legacy does (nothing restarts a dead engine). `test_rule049_target_*` (`target_only`) pin the
approved behaviour: restart once when `process.poll()` is not None, no restart while the process
lives, a second failure raises `SynthesisError`, at most one restart per utterance.
Against legacy the target tests are expected to FAIL (4 of 5 fail; the "live engine, no restart"
case passes there because legacy never restarts).

## Contract with the implementation

The module is loaded as `dnv.adapters.dengjen_grpc` with fake sibling modules `dnv.aio`,
`dnv.const`, `dnv.helpers`, `dnv.japanese_dictionary`, `dnv.ports.tts_backend`, and a fake
`grpc_protos`. The real `auth.py` from `IMPL_DIR` runs on a fake `grpc.aio`. The implementation
must keep the legacy public names (`start_grpc_server`, `initialize`, `check_grpc_server`,
`terminate`, `close_channel`, `speak`, `DengjenGrpcBackend`, the module globals, and the private
helpers `_describe_exit_code`, `_with_espeak_hint`, `_wait_for_listening_port`,
`_reap_stale_grpc_servers`, `_reap_if_needed`) and reach `subprocess.Popen`, `secrets.token_urlsafe`
and `ctypes.WinDLL` through their modules.

## Adding a case

Use literal inputs and literal expected values read from the legacy code, put `ruleNNN` in the
test name, and use only fake tokens such as `fake-token-AAAA`.
