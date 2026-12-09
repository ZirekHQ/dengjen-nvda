# Transformation notes: update_grpc_protos.py (Python 3.13 to Python 3.13)

Status: publish made all-or-nothing on 2026-12-05; `modernize-verify` has not run on this code. The user accepted the three differences below.

## Evidence

- `equivalence cases executed: 84` (14 inputs, 6 outputs each; `analysis/dengjen-nvda/EQUIVALENCE.json`): none differ without approval. The comparison reads the recorded Linux outputs.
- Windows 10 VM, Python 3.13.7: 132 tests passed. `origin/main` (d02f531) there: 934 passed, 29 skipped, with a fresh `--basetemp` (the guest's default pytest temp folder denies access). Legacy and new, run on the same 14 development inputs there, differ only in D07, D08 and D09. The new side matches its recorded outputs apart from folder listings that hash CRLF stubs (legacy does too).
- Canary: removed the `_restore` call in `_publish` → 31 tests failed.
- Limits: the download was stubbed; `grpcio-tools` 1.85.4 ran for real. A killed process was not simulated.

## Accepted differences

| Input | Legacy | New | Reason |
|---|---|---|---|
| D07: proto that protoc rejects | Leaves the rejected proto in place | Stub folder unchanged | RULE-077 |
| D08: proto differs from the recorded checksum | Regenerates stubs, exit 0 | Exits 1 naming both digests; folder unchanged | RULE-077 |
| D09: lock without a `proto =` line | Regenerates stubs, exit 0 | Exits 1 naming the `bump` command | RULE-077 |

## Mapping

Target is `src/main/update_grpc_protos.py`; legacy is `legacy/dengjen-nvda/update_grpc_protos.py`.

| Behavior | Legacy lines | Target lines |
|---|---|---|
| Constants | 19-25 | 28-37 |
| `grpc_tools` guard | 52-56 | 40-45 |
| Proto URL | 28-29 | `update_dengjen_tts.proto_url` |
| Download and checksum | 62-63 | 48-56 |
| protoc command line | 36-49 | 59-72 |
| Gencode check (RULE-077) | 65-69 | 75-84 |
| Relative imports | 32-33, 70-71 | 87-91 |
| Staging and all-or-nothing publish | 63-71 | 94-154 |
| Entry point | 59-77 | 157-165 |

## Deliberate deviations

- The proto must match the `proto =` line of `dengjen-tts.lock`; the engine pin script's `bump` command writes it. The checksum is trust-on-first-use: it records what the tag served at bump time.
- Generation runs in a `.staging-*` folder in the repository root, outside what the add-on build packages. The root and the stub folder must share a filesystem for each swap to rename.
- All three stubs must exist and pass the gencode check before any file is replaced.
- Publishing is all-or-nothing on any error the script catches, including Ctrl+C: it restores the old contents and removes files that did not exist. A file that cannot be restored is named in a note on the original error. A killed process, power cut or second Ctrl+C can still leave a mix; recover with git. Rollback does not restore file permissions, and turns a symlink at a target name into a regular file (the four targets are tracked regular files).
- A staging folder that cannot be removed is reported on stderr and does not fail the run.
- In F10 (a folder where the `.pyi` belongs) the new code keeps all old files; legacy leaves a mix. This needs a person's acceptance at the next verify.
- Text files are read and written as UTF-8; legacy used the platform default, which is cp1252 on Windows.
- `proto_url`, `relativize_imports` and `_run_protoc` are no longer defined here under those roles: `proto_url` is imported, the other two are private.

## Not migrated

`PROTO_PATH_IN_REPO` moved to the engine pin script. Nothing else is dropped.

## Side by side: `main` (RULE-077)

```
diff -y --width=160 <(sed -n '59,72p' legacy) <(sed -n '157,165p' target)

def main():                                              | def main() -> None:
    _require_grpc_tools()                                      _require_grpc_tools()
    version, _ = read_lock()                                   version, _ = read_lock()
    proto_file = PROTO_DIR / PROTO_NAME                  |     proto = _download_proto(version, read_proto_digest())
    proto_file.write_bytes(_get(proto_url(version)))     |     # Staged in the repository root: ...
    _run_protoc(proto_file)                              |     with _staging(Path(".")) as staging:
    if GENCODE_MARKER not in (...).read_text():          |         _generate(staging, proto)
        raise SystemExit(...)                            |         _publish(staging, PROTO_DIR)
    grpc_file = PROTO_DIR / "dengjen_grpc_pb2_grpc.py"   <
    grpc_file.write_text(relativize_imports(...))        <
    print(f"Regenerated gRPC stubs from ... v{version}.")      print(f"Regenerated gRPC stubs from ... v{version}.")
```

## Overfitting check

Independent run, 2026-12-05: no overfitting and no spec violation. Three low findings:

| Finding | Outcome |
|---|---|
| Absolute staging paths broke `protoc` in a checkout path holding `os.pathsep` (reproduced on Linux) | Fixed: staging path is relative |
| `tempfile` creates an owner-only folder; on Windows the moved stubs would keep that permission (not run) | Fixed: plain `mkdir` |
| A killed run leaves `.staging-*` | Follow-up below |

The fixes have had no second independent check.

Second independent run, 2026-12-05, on the all-or-nothing publish: no test special-casing.

| Finding | Outcome |
|---|---|
| A failed restore stopped the other restores and replaced the original error (High) | Fixed |
| A staging cleanup error replaced a Ctrl+C, or failed a finished publish (Medium) | Fixed: reported on stderr |
| Rollback turns a symlink at a target name into a regular file (Medium) | Limit, under Deliberate deviations |

These fixes have had no independent check.

## Tests added after the tests were approved

- `protoc_output_folder_has_default_permissions`
- `real_protoc_accepts_a_checkout_path_holding_a_path_separator`

Both failed before the fix and pass on legacy. No approved assertion was edited.

Added with the second run's fixes, approved by the user on 2026-12-06 (all three failed in the VM before the fix; `intended_change`):

- `a_failed_restore_still_restores_the_rest_and_keeps_the_error`
- `cleanup_failure_after_a_publish_is_reported_not_raised`
- `cleanup_failure_does_not_replace_the_publish_error`

## Architecture review

Static review, 2026-12-05. Core requirements met; `_staging` over `tempfile` judged justified.

| Severity | Finding | Outcome |
|---|---|---|
| High | The committed lock has no `proto =` line | Porting PR, first follow-up below |
| Medium | A killed run leaves `.staging-*` under `addon/`, which the build packages; staging in the repository root avoids it | Open |
| Medium | No test pins that each swap is atomic | Open |
| Medium | A generated stub with no matching import publishes unchanged (legacy does the same) | Open |
| Low | `bump` fails with a bare `HTTPError` if the tag lacks the proto | Open |
| Low | The module imports private `_get` and `_sha256` | Open |
| Low | The missing-`grpc_tools` hint omits `--isolated` (legacy message) | Open |

Second static review, 2026-12-05, after the second overfitting fixes: no High or Medium findings. The atomic-swap row above is still open; staging in the repository root is done.

| Severity | Finding | Outcome |
|---|---|---|
| Low | `.gitignore` does not cover `.staging-*` | Follow-up below |
| Low | The "Not restored" note does not give the `git restore` command | Open |
| Low | A staged file removed from outside, with no earlier target, adds a false "Not restored" note | Open |

## Follow-ups for the porting PR

- Fix the four `ruff check` import-order (I001) errors in the module's test files.

- Commit a lock regenerated with `bump 4.0.3`; without the `proto =` line regeneration exits.
- Rewrite `tests/test_update_grpc_protos.py`: it stubs `read_lock` and `_run_protoc` and calls `relativize_imports`.
- Update `AGENTS.md` and `docs/modules/ROOT/pages/speech-engine-process.adoc` where they describe regeneration.
- A killed process leaves a `.staging-*` folder in the repository root: ignore it in git.
- The committed `dengjen_grpc_pb2_grpc.py` says `GRPC_GENERATED_VERSION = '1.85.1'`; the pinned tool writes 1.85.4.
- `grpcio-tools` 1.86.0 exists; the bump is separate from this module.

## Target versions

| Component | Version | Support ends | Checked (source, date) | Status |
|---|---|---|---|---|
| Python | 3.13 | 2029-10-31 (security fixes only since 2026-10-01) | endoflife.date, 2026-12-05 | supported |
| grpcio-tools | 1.85.4 (repo pin `1.85.*`; newest 1.86.0) | none published | pypi.org, 2026-12-05 | supported |
| protobuf (Python) | 7.36.x | none published | protobuf.dev version support, 2026-12-05 | supported |
