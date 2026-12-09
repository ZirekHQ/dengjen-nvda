# sd/voice_migration.py to Python 3.13

Legacy baseline: `12f2533`. All runs: Windows VM, Python 3.13.7, pytest 9.2.0.
Equivalence is by dual execution: old and new code ran on the same inputs.
Target versions come from the brief (Python 3.13, NVDA 2026.1 minimum).

## Result

- Module suite: 100 passed (`test-results/junit.xml`).
- Old code against the same suite: the 83 pinned cases pass; the 17 `intended_change`
  cases fail, as they should.
- Repo suite: 1291 passed, 29 skipped, both before and after swapping in the new module.
- equivalence cases executed: 12. Same 9, differs and approved 3.
- Canary: `merge_levels=len(_PIPER_SUBPATH) + 1` (merges inside voice folders) → 4 tests failed.
- All 140 legacy lines have a replacement.

Evidence is in `analysis/dengjen-nvda/equivalence/sd-voice_migration.py/`.

## Accepted differences

Accepted by austek on 2026-12-08. All three come from the two changes approved in the
plan.

| Case | Old | New |
|---|---|---|
| `old-staging-folder-listed` | Lists and copies `dan.importing` as a voice | Leaves it out |
| `copy-runs-out-of-space` | Leaves `bob.importing` behind | Removes it, raises the same error |
| `copy-onto-a-file` | Leaves `amy.importing` behind | Removes it, raises the same error |

## Mapping

Old: `addon/synthDrivers/dengjen_neural_voices/voice_migration.py`. New:
`src/main/voice_migration.py`.

| Behaviour | Old lines | New lines | Rule |
|---|---|---|---|
| Names and constants | 33-38 | 28-32 | |
| Config path default | 41-44, 51-52 | 35-42 | |
| Old data folder | 47-48 | 45-47 | |
| Old add-on detection | 55-62 | 50-58 | RULE-070 |
| List importable voices | 65-78 | 61-77 | RULE-071 |
| Copy through a staging folder | 81-100 | 80-114 | RULE-071 |
| Move without overwriting | 103-114 | 117-129 | RULE-070 |
| Migration entry point and logs | 117-140 | 132-157 | RULE-070 |

## Deliberate deviations

- `.importing` folders in the old voices are not listed for import (accepted fix Q27).
- A copy that raises `OSError` removes that voice's staging folder and raises the same
  error. Voices copied earlier stay.
- Staging cleanup clears the read-only attribute first, both before and after a copy.
  The old code could not delete such a staging folder, so every retry failed. Added after
  the review, at your request. Two tests; both failed in the VM before the fix. None of
  the 12 comparison cases covers it.
- `STAGING_SUFFIX` is public, so the voice listing code can use one value.
- `_move_tree(depth)` became `_move_missing(merge_levels)`. Same depths.

## Not migrated

Nothing. All public names and signatures are kept.

## Old behaviour kept on purpose

- Staging cleanup runs only on `OSError`.
- The `.importing` match is case sensitive.
- A failed import logs nothing here; the dialog logs it and reports only failure, even
  after some voices were copied.
- An empty old voice folder that collides with a new one makes migration return False on
  every listing.
- An empty new voice folder hides the old voice from import.
- A file named `<key>` or `<key>.importing` makes the import fail every time and blocks
  later voices.
- The automatic move still carries `.importing` folders across.
- If only `rmdir` fails, the log still says the voices "already exist".
- Folders such as `.downloads` are listed as importable. Whether Sonata creates them is
  unverified.

## Not pinned by tests

An `OSError` from listing the old folder, exact strings for non-normalised config paths,
and live links.

## Follow-ups

- Porting PR: the domain voice system imports `STAGING_SUFFIX` from this module. This
  replaces the earlier plan to move it into the constants module.
- The domain voice system's rewrite suite loads the old `voice_migration.py`. Point it at
  this one when that import changes, or it breaks.
- Porting PR: remove the `# RULE-NNN` comments; they point at an untracked folder.
## Side by side: move without overwriting (RULE-070)

Old:

```python
def _move_tree(src, dst, depth=0):
    os.makedirs(dst, exist_ok=True)
    for name in os.listdir(src):
        src_path = os.path.join(src, name)
        dst_path = os.path.join(dst, name)
        if os.path.isdir(src_path) and os.path.isdir(dst_path):
            if depth + 1 < _VOICE_DIR_DEPTH:
                _move_tree(src_path, dst_path, depth + 1)
        elif not os.path.lexists(dst_path):
            os.rename(src_path, dst_path)
    with contextlib.suppress(OSError):
        os.rmdir(src)
```

New:

```python
def _move_missing(source, target, merge_levels):
    """Move what `target` lacks, merging `merge_levels` deep; drop an emptied `source`."""
    os.makedirs(target, exist_ok=True)
    for name in os.listdir(source):
        source_path = os.path.join(source, name)
        target_path = os.path.join(target, name)
        if os.path.isdir(source_path) and os.path.isdir(target_path):
            if merge_levels:
                _move_missing(source_path, target_path, merge_levels - 1)
        elif not os.path.lexists(target_path):
            os.rename(source_path, target_path)
    with contextlib.suppress(OSError):
        os.rmdir(source)
```

## Architecture review

No HIGH or MEDIUM finding. The reviewer found no test-specific special-casing.

| Finding | Severity | Outcome |
|---|---|---|
| A read-only file in an old voice survives `rmtree(ignore_errors=True)` on Windows, so a failed copy can leave staging behind and block retries | Low | Reproduced in the VM, then fixed (deviations above) |
| Docstring said any `OSError` is logged | Low | Docstring updated |
| `_move_missing` docstring omitted that it removes `source` | Low | Docstring updated |

The review ran before these fixes, so no independent reviewer has seen the read-only fix.
The final test runs ran after all of them.
