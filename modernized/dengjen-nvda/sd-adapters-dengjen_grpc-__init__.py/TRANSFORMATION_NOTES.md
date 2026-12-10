# sd/adapters/dengjen_grpc/__init__.py to Python 3.13

Legacy baseline: `12f2533` (743 lines). New module: `src/main/__init__.py` (about 780 lines, plus an unchanged copy of `auth.py`).
Equivalence is trace-based; legacy was not executable here (Windows only: the helper exe, NVDA modules, vendored native wheels).
Evidence comes from fake-based characterization tests run against a scratch copy of the legacy file, plus `tests_contract/` against the real engine in the Windows VM.
Target versions come from the brief (Python 3.13).

## Result

- Module suite, target mode: 148 passed, 5 deselected (`test-results/junit.xml`).
- equivalence cases executed: 148 of 148 selected.
- Same suite against the legacy copy: 139 pass, 2 fail. The failures are the two `legacy_only` RULE-049 tests that pin "dead engine is never restarted", the behavior you approved changing.
- Legacy vs new, per-test outcomes judged by `compare.py`: 7 cases, same 7, differs 0 (`analysis/dengjen-nvda/equivalence/sd-adapters-dengjen_grpc-__init__.py/`).
- Canary: `_owned_by_this_process` parent-pid check flipped from `==` to `!=` → 8 tests failed. Restored; green.
- Voice-switch restart (deviation 7), 2026-12-10, Linux: target mode 158 passed, 5 deselected. The first 8 new tests in `test_rule049_load_voice.py` failed first (7 failed, 1 passed; the passing one pins "a live engine is not restarted").
- Canaries for deviation 7, scratch copies only: every caller starts its own relaunch (the shared-task check replaced by `if True:`) → 1 test failed; `asyncio.shield` removed from `_recover` → 1 test failed (the cancellation test, added after the independent check found the gap).
- Shutdown cancel (deviation 7), 2026-12-10, Linux: target mode 160 passed, 5 deselected. Both new tests failed first: the relaunch stayed pending after `terminate()`, and a closed relaunch loop raised `RuntimeError` out of `terminate()` before the engine stopped. Canaries: the `_cancel_relaunch()` call in `terminate()` replaced by `pass` → 1 test failed; `except RuntimeError` in `_cancel_relaunch` narrowed to `except KeyError` → 1 test failed.
- Ruff check and format: clean, no suppressions.
- Real engine, Windows VM (`tests_contract/`, final code): 21 passed, 1 xpassed, 1 failed. The failure is the untracked baseline probe `test_engine_killed_mid_session_fails_speech_and_is_not_restarted`, which asserts the old no-restart behavior, so it fails by design. At baseline the same suite gave 18 passed, 1 xpassed and 4 latency-ceiling failures from VM speed; the final run passed all four latency tests.
- Legacy lines retired: 743. The new file is not shorter: small helpers, no docstrings and formatter line breaks cost about 40 lines.

## Deliberate deviations

| # | Deviation | Why |
|---|---|---|
| 1 | RULE-049: when synthesis fails and the helper process has exited, restart once and retry the utterance; a second failure, a live helper, or chunks already delivered raise a plain `SynthesisError` | Approved option (b). The reviewer marked the legacy statement wrong. |
| 2 | Engine state lives in one `_EngineState` (`_STATE`). The legacy module-level names (`CHANNEL`, `GRPC_SERVER_PROCESS`, ...) are kept as read/write properties on a `ModuleType` subclass | The brief's end state is one owner for engine state; the characterization tests and other modules read and assign the old names. |
| 3 | `_STATE.closing`, set first in `terminate()`, stops a mid-session restart from spawning a detached helper during shutdown; an explicit `initialize()` clears it | Architecture review HIGH #2. |
| 4 | Legacy docstrings and comments dropped; rule-ID section banners kept | Repo comment policy. |
| 5 | `test_rule048_failed_check_leaves_saved_token_in_globalvars_incidental` removed from the suite | It pinned an incidental token leak, not a rule. |
| 6 | The adapter remembers each voice it loaded (config path, plus the options set on it) in `_STATE.voices` and replays them after a RULE-049 restart, before the retry. A voice that comes back under another key, or fails to load, fails the utterance with `SynthesisError`. `terminate()` clears the memory. A voice that fails to reload is logged and forgotten, so one deleted voice cannot stop the others from replaying. | Architecture review HIGH #1, option 1 approved. A VM probe showed the restarted engine answers `NOT_FOUND ... has not been loaded`. |
| 7 | RULE-049 also covers a voice switch: when `load_voice` fails and the helper has exited, the adapter restarts it once, replays the remembered voices and loads the voice again. A second failure, a live helper, a failed restart or shutdown raise `VoiceLoadError`. Overlapping restarts from speech and a voice switch join one relaunch (`_STATE.relaunch`). The voice-switch wait is `STARTUP_TIMEOUT` plus `CALL_TIMEOUT` per remembered voice. `terminate()` cancels a relaunch that is still running. | Ported from add-on commit `215eb7f`. A second relaunch reaps the first one's new helper, so the relaunches must not overlap. |
| 6 | `auth.py` copied unchanged into `src/main/` | The tests load it from `IMPL_DIR`. It is a separate module in the topology and not migrated here. |

Tried and reverted: running `start_grpc_server` through `aio.run_in_executor` so a restart would not block the loop. On the real engine it made `load_voice` time out (3 of 4 runs) and pushed Kokoro first-chunk latency to 2.9 s against a 1.7 s ceiling; legacy and the inline version passed 5 of 5 runs. `start_grpc_server` runs inline on the loop as in legacy. A restart therefore blocks the loop for up to the 10 s handshake.

## Not migrated

- `bench()` (legacy 649): dead code, no callers.
- `_synthesis_settings` (legacy 581): inlined into `set_synth_options`.

## Unpinned behavior

- A failed restart, or a failure after chunks were already yielded, raises `SynthesisError` with the original message and no further retry.

## Mapping

| Legacy lines | New lines | Behavior |
|---|---|---|
| 17-36 | 118-124, 149-156 | RULE-042: VC++ runtime check and report |
| 37-112 | 126-147 | VC++ warning dialog |
| 114-150 | 161-195 | RULE-044: port handshake, exit-code hint |
| 152-276 | 200-290 | RULE-047: saved-state clearing, reaping |
| 277-304 | 295-317 | RULE-043: previous-server release, eSpeak data dir and hint |
| 305-394 | 317-433 | RULE-043/044/045: reuse or launch (split into 8 helpers) |
| 397-444 | 438-494 | RULE-045/046: channel interceptors, channel reuse |
| 445-472 | 497-514 | channel close, dead-loop path |
| 473-498 | 519-549 | RULE-050: terminate, atexit |
| 499-563 | 555-583 | RULE-048: readiness check, stale-state clear |
| 564-648 | 586-665 | gRPC wrappers, `speak` |
| 649-656 | none | `bench` dropped |
| 657-743 | 688-775 | `DengjenGrpcBackend`, error mapping, RULE-048 retry, RULE-049 restart |

## Side-by-side (port handshake, no credentials)

```
legacy                                           new
def _wait_for_listening_port(...):               def _listening_port(log_path):
    deadline = time.monotonic() + timeout            try: content = Path(log_path).read_bytes()...
    while True:                                      except OSError: return None
        try: read log; except OSError: content=""    match = _LISTENING_LINE_RE.search(content)
        match = _LISTENING_LINE_RE.search(content)   return int(match.group(1)) if match else None
        if match: return int(match.group(1))
        exit_code = process.poll()                   def _raise_if_not_ready(process, deadline, limit):
        if exit_code is not None: raise RuntimeError     exit code check -> RuntimeError
        if time.monotonic() >= deadline: raise Timeout   deadline check -> TimeoutError
        time.sleep(poll_interval)
                                                     def _wait_for_listening_port(...):
                                                         while (port := _listening_port(log_path)) is None:
                                                             _raise_if_not_ready(process, deadline, limit)
                                                             time.sleep(poll_interval)
                                                         return port
```

Same messages, same order of checks (port line, then exit, then deadline), same poll interval.

## Architecture review

Reviewer: architecture-critic (sonnet). HIGH items:

- HIGH #2, restart racing shutdown: applied (deviation 3, two tests).
- HIGH #1, restarted engine may have no voices loaded: **applied (deviation 6, 7 tests in `test_rule049_voices.py`).** In the Windows VM the probe that kills the helper mid-session failed before the fix (`NOT_FOUND: voice has not been loaded`) and passes after it (5 passed with `test_dengjen_grpc_backend_contract.py`). The original finding follows. Voices are loaded once through the domain layer; `_restart_engine` only relaunches the helper. If the engine keeps voice state per process, the retried utterance fails with an unknown voice key and RULE-049 changes only which error the user hears. Not verified against the real engine. Fixing it means reloading voices after a restart (a callback the domain registers, or moving the retry into `DengjenTextToSpeechSystem`), which spans the domain layer and is outside this module's plan. Suggested next step: a contract test in the VM that kills the helper mid-session and expects a successful second utterance.

MEDIUM and LOW, not applied:

- Concurrent utterances failing on one crash can interleave restarts and leak a channel; add an `asyncio.Lock` and a restart generation counter.
- Alias properties have no deleter, so `mock.patch.object` on those names may fail on teardown (the suite passes today).
- `synthesize`, `close_channel`, `_show_vcruntime_warning` and `_terminate_stale_grpc_helpers` exceed 15 lines.
- `_SAVED_NAMES[:2]` in `_clear_stale_server_state` should be a named constant; the globalVars deletion loop is duplicated.
- `_open_for_handover` exists only to satisfy SIM115; the `object | None` fields could carry real types; docstrings and banner prose still break the comment policy.

## Follow-ups

- Add the VM kill-and-respeak probe to `tests_contract/` as a real contract test; it exists only as an untracked scratch file in `.claude/worktrees/start-baseline`.
- `modernize-verify` for an independent verdict; a PR with CI green; `tests_contract/` green on Windows CI.
- `auth.py` is the next module in this topology.
