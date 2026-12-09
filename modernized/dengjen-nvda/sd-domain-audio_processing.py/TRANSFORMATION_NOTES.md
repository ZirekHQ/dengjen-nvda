# Transformation notes: sd/domain/audio_processing.py

Target: Python 3.13 (NVDA add-on), standard library only. Legacy: `addon/synthDrivers/dengjen_neural_voices/domain/audio_processing.py` at `12f2533` (138 lines), unchanged on `origin/main` at `ec8b789`. New: `src/main/audio_processing.py` (114 lines). Legacy ran here, so equivalence is measured by running both, not trace-based.

Versions: Python 3.13 supported to 2029-10-31 (brief table, checked 2026-12-05). Run on Python 3.13.7, pytest 9.2.0, in the Windows VM.

## Mapping

| Behavior | Legacy lines | New |
|---|---|---|
| RULE-015 split samples | 29-36, 59-72, 116-123 | `_split_whole_samples`, `process_chunk` |
| RULE-012 loudness | 74-93 | `_next_gain`, `_amplified` |
| RULE-013 night mode | 95-105 | `_softened` |
| RULE-014 pan gains | 55-57, 107-114 | `_constant_power_gains`, `_panned` |
| Effect order | 125-134 | `process_chunk` |
| Flush | 136-138 | `flush` |

The constructor, `process_chunk`, `flush`, the four public attributes and the private `_remainder`, `_norm_gain`, `_night_mode_prev` keep their names. `tests/test_audio_processing.py` and `tests/test_synth_driver.py` pass unchanged with the new module (141 passed).

## Deliberate deviations

1. RULE-012 (brief Q21, accepted at the plan gate 2026-12-08): with normalisation on, samples stop at -31128 as well as +31128. Legacy let negative samples reach -32768.
2. `process_chunk(None)` now raises `TypeError`. Legacy returned `b""` when no byte was held. Outside the typed contract; the driver passes bytes.

## Not migrated

- `_array_to_pcm`, `_pcm_to_array`: replaced by `array` calls. `_pcm_to_array`'s odd-byte trim and the second empty check were unreachable.
- Output clamps in night mode and panning: unreachable. Night mode scales a weighted average of int16 values by 0.55; both pan gains lie in [0, 1].

## Quirks kept and pinned

- Normalised output depends on how the stream is chunked.
- A silent first chunk starts the gain at 1.0.
- `flush` keeps gain and filter state.
- Assigning `pan` after construction does not change the stereo gains.
- A NaN pan becomes 1.0.
- Split bytes are rejoined with all effects off (RULE-015 says "given effects are on").

## Evidence

- Tests: 119 passed (110 characterization, 9 intended-change), `test-results/junit.xml`. Against legacy the 110 pass and the 9 fail.
- equivalence cases executed: 20. Result of `compare.py`: 17 same, 3 approved differences, 0 differs, 0 missing (exit 0). The maintainer accepted all 3 on 2026-12-08.
  - `normalise-negative-ceiling`: the case built to show the change.
  - `normalise-speech`: 22 of 5600 samples differ.
  - `all-effects`: 725 of 11200 samples differ. Night mode's filter state carries the capped value into later samples.
- Attribution: all 20 new outputs are byte-identical to legacy with only the -31128 floor added (`legacy_plus_floor/`, outputs in `floor/`).
- Files: `analysis/dengjen-nvda/equivalence/sd-domain-audio_processing.py/`.
- Canary: negative limit `-_PEAK_LIMIT` to `-_PEAK_LIMIT - 1` → 8 tests failed. `int` to `round` in `_panned` → 25 tests failed. Both on scratch copies.
- `ruff check` and `ruff format --check` pass.

## Side by side (RULE-015)

Legacy keeps the leftover byte through three branches (lines 59-72):

```python
data = self._remainder + chunk
if len(data) < 2:
    self._remainder = data
    return b""
odd = len(data) % 2
if odd:
    self._remainder = data[-odd:]
    data = data[:-odd]
else:
    self._remainder = b""
```

New does it in one split (lines 23-27 and 96-99):

```python
end = len(data) - len(data) % _SAMPLE_WIDTH
return data[:end], data[end:]
...
data, self._remainder = _split_whole_samples(self._remainder + chunk)
if not data:
    return b""
```

## Architecture review (sonnet critic): 0 HIGH, 0 MEDIUM, nothing applied

The critic also ran 6,000 random streams against the floored legacy with no mismatch in output or state (Python 3.14.8, not the target).

- LOW: annotate `array.array[int]`.
- LOW: add `-> None` to `__init__`.
- LOW: the `# RULE-0NN` comments point at the untracked `analysis/` folder. Strip them in the porting PR.

## Follow-ups

- Phase 5, the synth driver (Q21): keep the gain across speech tasks and reset it on a voice change. The driver builds a new processor per task. Keeping a whole processor would also keep its filter state and pan, so Phase 5 needs a way to carry the gain alone.
- The voice domain module (Q20): pause length for stereo players is handled there, not here.
- Porting PR: replace the module in `addon/`, add the negative-ceiling tests to `tests/test_audio_processing.py`, strip the rule comments.
