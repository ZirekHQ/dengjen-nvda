# sd/domain/tts_system.py to Python 3.13

Verdict: the new module behaves like the old one except for the approved changes below.
Legacy baseline: `12f2533`. All runs: Windows VM, Python 3.13.7, pytest 9.2.0.
Python 3.13 is supported until 2029-10-31 (brief table, checked 2026-12-05). No new dependency.

## Evidence

| Check | Result |
|---|---|
| Module tests, new code | 221 passed (2026-12-10, Linux) |
| Module tests, old code | 195 characterization pass; 26 intended-change tests fail (2026-12-10) |
| Old against new | equivalence cases executed: 22; 15 same, 7 approved differences, 0 missing |
| Repository `tests/`, before and after the swap | 1291 passed, 29 skipped both times |
| Ruff check and format check | clean |

Canary: remove the retry after a failed load → 10 tests failed.
Canary: assign `remote_id` first in `_apply_loaded` → 1 test failed.
Both lines were restored before the final runs.

Equivalence is by dual execution with a fake engine and stubbed NVDA modules. No real engine
or real NVDA ran. Cases, outputs and logs: `analysis/dengjen-nvda/equivalence/sd-domain-tts_system.py/`.

## Mapping

Both columns refer to `tts_system.py`: old `domain/tts_system.py`, new `src/main/tts_system.py`.

| Behaviour | Old lines | New lines | Rules |
|---|---|---|---|
| Errors, scales | 41-54 | 58-70 | |
| Silence and speech providers | 56-84 | 73-105 | RULE-011 |
| Voice description from a folder | 116-156 | 162-204 | RULE-034 |
| Shared background load, lazy attributes | 158-227 | 206-274 | RULE-035 |
| Tuning values | 229-278 | 139-159 | |
| Speaker and variant keys on a voice | 243-295 | 109-116, 276-301 | RULE-033 |
| Synthesis and punctuation gate | 297-311 | 303-319 | RULE-017 |
| Speech options | 313-350 | 322-357 | |
| System construction, context, shutdown | 352-378 | 392-423 | RULE-024 |
| Voice and speaker selection | 380-408 | 425-452 | RULE-036 |
| Language selection | 409-436 | 360-370, 454-480 | RULE-032 |
| Volume, rate, pitch | 437-465 | 373-397 | |
| Providers and listings | 467-491 | 482-498 | |
| Voice loaders | 492-521 | 499-537 | RULE-034, RULE-071 |

## Deliberate deviations

Approved by the maintainer at the plan gate on 2026-12-08.

| Change | Why |
|---|---|
| Silence takes `channels` (default 1) | RULE-011, Q20 |
| A bare family voice such as `en` matches `en_US` | RULE-032, Q22 |
| An `x-` request raises `VoiceNotFoundError`; the old code crashed | RULE-032 |
| A voice with no language never matches by family; the old code crashed | RULE-032 |
| "default" is the speaker with the lowest id; the old code raised `KeyError` | RULE-036, Q23 |
| `*.importing` folders are not listed and nothing is written into them | RULE-071, Q27 |
| The unused `directory_name_prefix` parameter is gone | Dead parameter |
| Reading or writing a tunable prosody value loads the voice first; the old code sent `None` as the voice id | Review follow-up; approved by the user (austek) 2026-12-10 |
| A failed load leaves no `config_path` behind | Review follow-up, user 2026-12-10 |
| A load worker that cannot start fails the load and a later load retries; the old code left the load pending forever | Review follow-up, user 2026-12-10 |

Internal only: two descriptors replace six property pairs, and `get_voice_variants` is the
module function that also serves the voice properties.

## Side by side: speaker "default"

```
old                                                     new
if new_speaker == FALLBACK_SPEAKER_NAME:                if new_speaker == FALLBACK_SPEAKER_NAME:
    self.speech_options.speaker = (                         new_speaker = voice.speakers[min(voice.speakers)]
        self.speech_options.voice.speakers[0])          elif new_speaker not in voice.speaker_names:
elif new_speaker in ...voice.speaker_names:                 raise SpeakerNotFoundError(...)
    self.speech_options.speaker = new_speaker           self.speech_options.speaker = new_speaker
else:
    raise SpeakerNotFoundError(...)
```

(Old lines rewrapped to fit.)

## Not migrated

Only the `directory_name_prefix` parameter.

## Kept as before, worth knowing

- Tuning values and `synthesize` on an unloaded voice do not load it; they send `None` as the id.
- A one-speaker map counts as multi-speaker.
- Restoring the synthesis context does not restore the speaker; the engine holds it.
- `"..."` and `"."` are synthesised.

## Follow-ups

- Stereo pauses stay half length until the driver passes the channel count (Phase 5).
- The porting PR moves the `.importing` suffix into the shared constants module, so the
  importer and this module use one value.
- If starting the load thread raises, the stored future never completes and later loads hang.
  Old behaviour, kept. Fixing it needs your approval.
- During or after a failed load, reading `config_path` returns at once.
- Cancelling the future from `begin_load` makes the load thread fail.
- An empty engine voice id never counts as loaded and is not reloaded.
- Without `config.json`, folder order decides which other JSON file is used.

## Architecture review

No HIGH finding. The reviewer also found no test-specific special-casing.

| Finding | Severity | Outcome |
|---|---|---|
| The channel count does not reach users yet | Medium | Follow-up above |
| No test pinned "`remote_id` assigned last" | Medium | Test added, canary confirms it |
| Load future was stored after the thread start | Low | Old order restored |
| `voices=None` raised a different error | Low | Old behaviour restored |
| Duplicate `.importing` suffix | Low | Follow-up above |
| `# RULE-NNN` comments point at an untracked folder | Low | Kept here for traceability; remove in the porting PR |
| Shutdown docstring did not say what stops the engine | Low | Docstring updated |

The review ran before these fixes. All test runs above ran after them.

Not rerun: afterwards the test files were reformatted, and one bare attribute read became
`_ = voice.no_such_attribute` to clear lint warning B018. The rerun failed to start because
the host disk was nearly full. `test-results/junit.xml` (219 tests, 0 failures) is from the
run before that formatting. The new module did not change after that run.
