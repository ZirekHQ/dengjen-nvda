# Transformation notes: update_dengjen_tts.py (Python 3.13 to Python 3.13)

Status: tests pass and the user has accepted the differences below. The last `modernize-verify` verdict is NOT PROVEN; it predates the RULE-077 digest tests and must run again.

## Evidence

- `equivalence cases executed: 26` (dual execution, `analysis/dengjen-nvda/EQUIVALENCE.json`): 15 same, 11 different and approved, none unapproved.
- Characterization and change tests: 201 passed (`test-results/junit.xml`): 117 unchanged-behavior, 84 `intended_change`.
  - The legacy run predates the proto checksum: 115 unchanged-behavior tests passed on the legacy script then (`IMPL_DIR` points at `legacy/`). Of 68 `intended_change` tests, 63 failed and 5 passed on legacy.
- Canary: `if not DIGEST_RE.match(digest)` changed to `if not digest` in `read_proto_digest` → 4 tests failed.
- Canary: removed `and not damaged` from the skip condition in `_converge` → 14 tests failed.
- Canary: removed `:` from the characters `_is_plain` rejects → 2 tests failed.
- Seven further wrong implementations (stale delete after install, pending record forgetting earlier names, case-sensitive suffix, NOTICE not written last, pending file never removed, record not rewritten on skip, non-atomic record write) each failed at least one test.
- Limits: tests and dual execution ran on Linux only. Dual execution used a scratchpad harness with the network stubbed (local 127.0.0.1 servers, fake token) and the real 4.0.3 engine zip. The engine binary was never run. Windows behavior is reasoned, not run.

## Accepted differences

| Case | New behavior | Reason |
|---|---|---|
| get-redirect-target | Redirect target receives no `Authorization` header | SEC-011 |
| fetch-real-marker | Marker lists the installed binaries after the stamp line | RULE-074 |
| fetch-real-altered-exe | Altered exe is detected and reinstalled | SEC-013 |
| fetch-upgrade-drops-dll | File of the previous engine is removed | RULE-074 |
| bump-named-whole-lock | Lock gains `file = <sha256> <name>` lines | RULE-074 |

The user accepted all five on 2026-12-05; each case carries `approvedDifference` in `analysis/dengjen-nvda/equivalence/cases.json`.

Proto checksum (RULE-077), accepted by the user on 2026-12-05: `bump` downloads the proto before the zip, the lock gains `proto = <sha256>`, and a failed proto download leaves the lock unchanged. This covers `bump-named`, `bump-named-draft`, `bump-latest-filtered`, `bump-latest-page-3`, `bump-no-digest`, `bump-wrong-digest`, the added line in `bump-named-whole-lock`, and verify inputs F12, F13, F15, F16, F19, F20, F24 to F27 and F30.

## Mapping

Target is `src/main/update_dengjen_tts.py`; legacy is `legacy/dengjen-nvda/update_dengjen_tts.py`.

| Behavior | Legacy lines | Target lines |
|---|---|---|
| Constants | 18-25 | 20-34 |
| Authenticated GET (SEC-011) | 28-33 | 63-69 |
| Read pin; `read_lock` keeps its signature | 36-45 | 72-85, 118-135 |
| Proto digest (RULE-077) | none | 87-96 |
| Write pin | 48-49 | 137-142 |
| Asset URL | 52-54 | 144-146 |
| Extract and install | 57-64 | 99-116, 153-163, 208-223 |
| Fetch, skip and marker (RULE-074, SEC-013) | 67-83 | 165-206, 225-262 |
| Stable release filter (RULE-075) | 86-93 | 265-273 |
| Release lookup (RULE-075) | 96-107 | 276-288 |
| Release digest check | 110-116 | 291-297 |
| Bump (RULE-075) | 119-126 | 300-317 |
| Command line | 129-139 | 320-334 |

## Deliberate deviations

- Lock holds a hash per installed file; every `fetch` verifies them (RULE-074, SEC-013). A lock without them stops `fetch` with the `bump <version>` command to run.
- `fetch` deletes files a previous fetch recorded and the new pin drops, after the new zip verifies.
- An unrecorded `.dll` or `.exe` in `bin/` stops `fetch` and is named, never deleted.
- `bin/.dengjen-tts-fetched.pending` records what an interrupted run may have written. Records are written to a `.tmp` file and renamed.
- Every successful `fetch`, including a skip, rewrites the marker, so a one-line legacy marker gains the file list.
- The token header is not forwarded on redirects (SEC-011).
- `bump` opens the verified zip and refuses one that lacks the exe or NOTICE, or holds names the lock cannot record. Legacy pinned any bytes matching the digest.
- `write_lock` is replaced by `write_pin(Pin)`. `REPO`, `read_lock` and `_get`, which `update_grpc_protos.py` imports, stay compatible.
- Text files are read and written as UTF-8.
- `fetch` and `bump` skip zip entries whose name contains `:`; legacy installed them. On Windows such a name can write outside `bin/` (reasoned, not run). Intended; accepted by the user, 2026-12-05 (verify input F04).
- The lock decides whether an install is complete, so an engine with no DLL is no longer downloaded on every `fetch` (RULE-074). Intended; accepted by the user, 2026-12-05 (verify input F05).

RULE-075 is unchanged, including no draft or pre-release check on a named version.

## Preserved legacy quirks (approved with the tests)

- A missing `bin/NOTICES/` makes `fetch` fail after writing engine files.
- A release without a Windows asset raises a bare `StopIteration`.
- A version argument ending in a newline is accepted.

## Proto checksum, added for `update_grpc_protos.py` (RULE-077)

`bump` downloads the release's proto before the zip and writes `proto = <sha256>` to the lock; `read_proto_digest` reads it; `fetch` ignores it. `write_lock`'s replacement is now `write_pin(Pin, proto_sha256)`. The checksum is trust-on-first-use. The checksum is accepted under "Accepted differences".

## Not migrated

Nothing. The legacy script has no dead code or unreachable branch that was dropped.

## Side by side: release lookup (RULE-075)

`diff -y --width=160 <(sed -n '86,107p' <legacy>) <target, same functions>`

```text
def _is_stable_grpc(release):						      |	def _is_stable_grpc(release: dict) -> bool:
    tag = release["tag_name"]							    tag = release["tag_name"]
    return (								      |	    return bool(
        tag.startswith(TAG_PREFIX)						        tag.startswith(TAG_PREFIX)
        and VERSION_RE.match(tag.removeprefix(TAG_PREFIX))			        and VERSION_RE.match(tag.removeprefix(TAG_PREFIX))
        and not release["draft"]						        and not release["draft"]
        and not release["prerelease"]						        and not release["prerelease"]
    )										    )


def fetch_release(version):						      |	# RULE-075: a named version is taken as published, draft or pre-release inclu
    """Returns the release tagged for `version`, or the newest stable (non-dr |	def fetch_release(version: str | None) -> dict:
									      >	    """Return the release tagged `version`, or the first listed stable grpc r
    base = f"https://api.github.com/repos/{REPO}/releases"			    base = f"https://api.github.com/repos/{REPO}/releases"
    if version:									    if version:
        return json.loads(_get(f"{base}/tags/{TAG_PREFIX}{version}"))		        return json.loads(_get(f"{base}/tags/{TAG_PREFIX}{version}"))
    for page in range(1, MAX_RELEASE_PAGES + 1):				    for page in range(1, MAX_RELEASE_PAGES + 1):
        releases = json.loads(_get(f"{base}?per_page=100&page={page}"))	      |	        url = f"{base}?per_page={RELEASES_PER_PAGE}&page={page}"
									      >	        releases = json.loads(_get(url))
        if match := next(filter(_is_stable_grpc, releases), None):		        if match := next(filter(_is_stable_grpc, releases), None):
            return match							            return match
        if len(releases) < 100:						      |	        if len(releases) < RELEASES_PER_PAGE:
            break								            break
    raise SystemExit(f"No stable {TAG_PREFIX}* release found in {REPO}.")	    raise SystemExit(f"No stable {TAG_PREFIX}* release found in {REPO}.")
```

## Architecture review

Reviewer: `architecture-critic`. No HIGH findings. It ran probes on Python 3.14.8 on Linux, not the test suite; its Windows points are reasoned.

| # | Severity | Finding | State |
|---|---|---|---|
| 1 | Medium | A crash before the marker write stranded files | Fixed (pending record) |
| 2 | Medium | `bump` could write a lock that `fetch` cannot read | Fixed |
| 3 | Medium | Migration message omitted the version | Fixed; porting follow-up below |
| 4 | Low | Names differing only in case | Fixed |
| 5 | Low | Case-sensitive comparison for hand-copied files on Windows; fails closed | Open |
| 6 | Low | Locale-dependent encoding | Fixed |
| 7 | Low | Reserved device names such as `NUL.dll` pass | Open |
| 8 | Low | Redundant condition | Fixed |
| 9 | Low | Marker had no type | Fixed |
| 10 | Low | `Pin` holds a dict: shallow immutability, unhashable | Open |
| 11 | Low | `fetch` over 15 lines | Fixed |
| 12 | Low | RULE comments refer to untracked `analysis/` notes | Kept: the transform requires rule IDs |

Second review (`architecture-critic`, 2026-12-05, proto checksum only): no HIGH findings. It ran probes but not the test suite.

| # | Severity | Finding | State |
|---|---|---|---|
| 13 | Medium | Nothing automatic checks `proto =` against the committed stubs, so a bump PR can keep stale stubs | Open; porting follow-up below |
| 14 | Low | A missing proto raises a bare `HTTPError` that names no URL or tag | Open |
| 15 | Low | A lock with no `version` line gives "run 'bump None'"; the only caller validates the version first | Open |
| 16 | Low | With two `proto =` lines the last one wins | Open |

## Overfitting check

Independent agent, run once on the code after the architecture fixes: no test special-casing.

| Finding | State |
|---|---|
| A skip never recorded the files of a one-line marker, so a later upgrade stopped on them | Fixed |
| Tests let several wrong implementations pass | Fixed (tests added) |
| Record writes not atomic | Fixed |
| `.pending` not ignored by git | Porting follow-up |

The fixes for these findings have **not** had a second independent check.

## Tests added after the tests were approved

- `test_update_dengjen_tts.py`: `upgrade_reports_only_the_install`.
- `test_update_dengjen_tts_changes.py`: `recorded_dll_outside_the_lock_is_not_skipped_over`, `interrupted_upgrade_can_be_reverted_without_cleanup`, `bump_rejects_a_name_the_lock_cannot_hold`, `fetch_rejects_names_differing_only_in_case`, `lock_without_file_lines_names_the_pinned_version`, `unreadable_marker_reinstalls`, `interrupted_upgrade_drops_old_files_before_writing_new`, `interrupted_install_has_written_all_but_the_notice`, `two_interrupted_upgrades_leave_nothing_unrecorded`, `locked_stale_file_stays_on_record`, `skip_records_the_files_of_a_one_line_marker`, `failed_record_write_keeps_the_previous_record`, and a `STRAY.DLL` case.
- After verification: `zip_entry_with_a_drive_prefix_is_not_installed`, approved by the user.
- `test_update_dengjen_tts_proto_pin.py`: `read_proto_digest_returns_the_pinned_digest` and `read_proto_digest_stops_on_a_missing_or_malformed_pin` (six cases), approved by the user.

No approved assertion was edited to make code pass.

## Follow-ups for the porting PR

- Commit a lock regenerated with `python update_dengjen_tts.py bump 4.0.3` together with the script; without `file =` lines every `fetch` exits.
- Update `tests/test_update_dengjen_tts.py`: 8 of 27 fail against the new script (7 call `write_lock`, 1 feeds `bump` a non-zip).
- `.gitignore`: cover `.dengjen-tts-fetched.pending` and `.dengjen-tts-fetched.tmp`.
- `.github/workflows/update-dengjen-tts.yaml`: commit message and PR body say "zip sha256" only (lines 83, 93, 97).
- `.github/actions/fetch-dengjen-tts/action.yaml`: no change needed; it runs `fetch` after the cache restore.
- Lint the new test files before moving them (6 ruff errors).
- SEC-013 stays open for the vendored-libraries script, which this module does not cover.
- Add a repository test that the committed `.proto` (line endings normalized) hashes to the lock's `proto =`, and regenerate stubs in the bump PR (review finding 13).

## Next dependent module

`update_grpc_protos.py` imports `REPO`, `read_lock` and `_get`. `read_lock` still returns `(version, sha256)` and ignores `file =` lines; `_get` now keeps the token off redirect targets.

## Target versions

| Component | Version | Support ends | Checked (source, date) | Status |
|---|---|---|---|---|
| Python | 3.13 (newest stable is 3.15; NVDA decides the version) | 2029-10-31 (security fixes only since 2026-10-01) | endoflife.date, 2026-12-05 | supported |
| NVDA | minimum 2026.1; newest 2026.3.2; last tested 2026.3.1 | none published | nvaccess.org/download, 2026-12-05 | supported |
| grpcio | 1.86.0 | none published | pypi.org, 2026-12-05 | supported |
| protobuf (Python) | 7.36.x | none published | protobuf.dev version support, 2026-12-05 | supported |
| dengjen-tts-grpc | 4.0.3 | none published (own project) | `dengjen-tts.lock` on `origin/main`, 2026-12-05 | supported |
