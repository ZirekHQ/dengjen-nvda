# Contributing to Dengjen Neural Voices

This project originated as a fork of [sonata-nvda](https://github.com/mush42/sonata-nvda) after the original author stepped back ([announcement](https://nvda-addons.groups.io/g/nvda-addons/message/27636)); it's since become its own independently maintained project, keeping the add-on working on current NVDA releases.

Contributions are welcome.

## Reporting a bug

Use the **Bug report** template at <https://github.com/ZirekHQ/dengjen-nvda/issues/new/choose>. The template asks for NVDA version, add-on version, OS, voice tested, steps to reproduce, and an NVDA log slice — please fill in as much as you can. Bugs filed without that info almost always end up labelled `needs/repro` until they have it.

For installation questions or general usage help, check the [readme](../README.md) first and then ask on the [NVDA add-ons community list](https://nvda-addons.groups.io/g/nvda-addons).

## Suggesting a feature

Use the **Feature request** template. Describe the *problem* you're trying to solve, not just the proposed feature — that often suggests cleaner alternatives.

## Development setup

The add-on is built with [SCons](https://scons.org/) targeting Python 3.13 (the version embedded in NVDA 2026.1+). On Windows or any platform with Python 3.13:

Install [`uv`](https://docs.astral.sh/uv/getting-started/installation/) first; `vendor_libs.py fetch` calls it.

```bash
python -m pip install --upgrade pip wheel
pip install scons markdown -r requirements-test.txt
```

## Building the add-on

From the repo root:

```bash
scons
```

The build produces a `.nvda-addon` file in the repo root. Install it by opening the file in NVDA (NVDA menu → Tools → Manage add-ons → Install from external source).

To rebuild the translation template (`.pot`):

```bash
scons pot
```

## Running tests

```bash
pytest                    # the stub-based suite -- runs anywhere, incl. Linux
pytest tests_contract/    # real dengjen-tts-grpc.exe   (Windows only)
pytest tests_gui/         # real wxPython               (Windows only)
pytest tests_e2e/ -v      # real NVDA, install to speech (Windows CI only)
uv run --isolated --no-build --group codegen --with-requirements requirements-test.txt pytest tests_codegen  # real protoc
```

Five trees, because the process-wide fakes they need are mutually exclusive:

| Tree | Fakes | Real | Runs on |
| --- | --- | --- | --- |
| `tests/` | NVDA, `wx`, `grpc` | add-on logic | Linux + Windows |
| `tests_contract/` | nothing — avoids NVDA entirely | `grpc`, `dengjen-tts-grpc.exe` | Windows |
| `tests_gui/` | NVDA | `wxPython` | Windows |
| `tests_e2e/` | nothing | a full NVDA install, driven end to end | Windows CI only |
| `tests_codegen/` | the release download | `grpc_tools.protoc` | Linux + Windows |

`tests/conftest.py` installs a stub `wx` into `sys.modules` for the whole process, so a test needing real wx cannot live there — hence `tests_gui/`. Same reason `tests_contract/` is separate: it needs the real `grpc` that `tests/` mocks. `pytest.ini`'s `testpaths = tests` keeps the Windows-only trees out of a bare `pytest`, and their test modules self-skip on other platforms, so a Linux `pytest` is always green.

You cannot run `tests_gui/` on Linux at all — wxPython publishes no Linux wheels on PyPI for any release, so `pip install`ing it there is a doomed source build. The tree self-skips instead (see below), and verification happens on the `windows-latest` CI leg.

`tests_e2e/` drives a real, disposable NVDA install end to end — installing the built add-on, working through its no-voice modal, downloading a real voice, speaking with it, and removing it again — using [nvda-addon-testkit](https://pypi.org/project/nvda-addon-testkit/). Unlike `tests_gui/`, this isn't something to run on a personal Windows machine either: it needs the `e2e` CI job's setup (a provisioned NVDA, `requirements-test-e2e.txt`). Treat it as CI-only and read its job output on GitHub Actions rather than trying to reproduce it locally. If you're changing that job itself, `nvda-testkit doctor` is worth running once in it to sanity-check the environment before the suite:

```bash
nvda-testkit doctor
pytest tests_e2e/ -v
```

### How the NVDA stubs work

`tests/nvda_stubs.py` fakes just enough of NVDA's internal API surface (`config`, `languageHandler`, `synthDriverHandler`, `speech.commands`, `nvwave`, `gui`, ...) to import and drive add-on code that would otherwise only run inside a real NVDA process. `install(*, stub_wx: bool = True)` is what `tests/conftest.py` calls; `tests_gui/conftest.py` calls `install(stub_wx=False)` to keep real wxPython. Two helpers do the work:

- `_stub_module(name, **attrs)` — registers a bare `types.ModuleType` in `sys.modules`, for NVDA modules the add-on only touches at the surface (e.g. `config.conf[...]`).
- `load_module_from_path(module_name, path, package=...)` — executes a real add-on `.py` file as a module under the stubs, so its actual logic runs and is covered, instead of being faked.

The stubbed `synthDriverHandler.SynthDriver` also carries `_AutoPropertyMeta`, a metaclass local to `install()` that mimics NVDA's `baseObject.AutoPropertyObject`, turning `_get_x`/`_set_x` pairs into a real `x` property. That is what lets tests do `driver.rate = 50` and have it call `_set_rate` — it's behaviour of the `SynthDriver` stub, not a helper a contributor can import and reuse elsewhere.

Intra-package submodules with hard platform dependencies (`grpc_client`, `aio`) stay fully stubbed in `tests/` rather than executed — tests assert against the calls the driver makes into them.

**Never stub a base class with a `MagicMock`.** Subclassing a `MagicMock()` instance does not raise: it silently produces a `MagicMock` and discards the class body, so every method under test becomes a no-op that still passes. Stub NVDA base classes as plain empty classes, the way `synthDriverHandler.SynthDriver` and `globalPluginHandler.GlobalPlugin` are.

### Adding tests for a new module

1. **Pure logic, no wx?** Put it in `tests/`. If the module only needs modules already stubbed, load it with `load_module_from_path` at the top of your test file (see `tests/test_synth_driver.py` for the pattern of loading `synthDrivers/dengjen_neural_voices/__init__.py` itself).
2. **Needs an NVDA API not yet stubbed?** Add a minimal `_stub_module(...)` call in `tests/nvda_stubs.py` — only the attributes actually touched.
3. **Needs real wx widgets?** Put it in `tests_gui/`, guard the module with `pytest.skip(..., allow_module_level=True)` on non-Windows (see any file under `tests_gui/` for the exact guard), and use the `nvda_gui` fixture for a real parent window.
4. Prefer driving real logic (a real `.py` file executed under stubs) over re-testing a mock; the goal is coverage of add-on code, not of the doubles.
5. **Needs a real, installed NVDA?** Put it in `tests_e2e/`, guard the module the same way as `tests_gui/` (non-Windows self-skip), and drive it through `nvda-addon-testkit`'s `nvda` fixture rather than any stub.

#### `tests_gui/` gotchas

Each of these cost a CI round or a review finding to nail down — read before writing a new `tests_gui/` test:

- **wx swallows exceptions raised inside event handlers.** It prints the traceback to stderr and moves on; nothing propagates to the test, so `pytest.raises` around a `ProcessEvent` call can never see an exception a handler throws. Assert an observable effect instead. The same applies to production code: a handler cannot *enforce* anything, which is why `ImmutableObjectListView` guards its row mutators by overriding them instead of from `EVT_LIST_INSERT_ITEM` (#87).
- **`IsEnabled()` is ancestor-aware**: it returns `False` if *any* ancestor is disabled, and several panels are disabled at construction. `IsThisEnabled()` reports only the widget's own flag. Pick the one your assertion actually means (`test_voice_manager_dialog.py` has examples of both, and of the bug you get from using the wrong one).
- **Never re-`Bind` a handler you're trying to verify, and never monkeypatch it.** `Bind` captures the bound method at construction time, so patching the instance attribute afterwards only proves `Bind` + `ProcessEvent` work — that's wxPython's job, not yours to re-test. Fire a real event at the construction-time binding and observe a collaborator the real handler calls (a mocked `gui.*` call, a mocked downloader class, a control's own state).
- **`gui.messageBox` returns `wx.YES` / `wx.NO` / `wx.OK` / `wx.CANCEL`, not `wx.ID_*`.** The `wx.ID_*` constants come from `wx.MessageDialog.ShowModal()`, a different API. The add-on compares `retval == wx.YES`, so a mock returning `wx.ID_YES` looks right but silently skips every confirm-then-act branch.
- **Key events need `SetKeyCode` *and* `SetId`, and focus is not what you think.** `wx.KeyEvent(wx.EVT_KEY_UP.typeId)` starts with no key; wxPython adds `SetKeyCode()` (there is no such setter in wxWidgets itself). Its constructor also takes no id, unlike `wx.CommandEvent`'s — and a `Bind(evt, handler, source)` filters on the event's id, so leaving it at 0 makes wx drop the event before the handler sees it, with no error. Call `SetId(window.GetId())`. And `AcceptsFocusFromKeyboard()` is `!m_disableFocusFromKbd && AcceptsFocus()` — it says nothing about enabled or shown state, so pair it with `IsEnabled()`. `CanAcceptFocusFromKeyboard()`, which combines them, is not exposed in wxPython. Note also that `ProcessEvent` reaches a handler regardless of whether a user could focus the control at all, so wiring tests prove nothing about keyboard reachability (#97).
- **Bind a dialog-wide key to `EVT_CHAR_HOOK` on the dialog, never a key event on a child.** Key events do not propagate up the hierarchy, so a handler on a child only ever runs while that child holds focus; the top-level window gets the char hook first, whichever child is focused. And `wxStaticText` overrides `AcceptsFocus()` to return false in every port, so keys bound to a static text are dead code — `SetCanFocus()` cannot rescue it, being implemented only in the GTK port (#101). A real char hook carries the focused window's id, so never give that `Bind` a source filter.
- **Walk tab order with `Navigate()`, not `wx.UIActionSimulator`.** The simulator imports fine on `windows-latest` and does nothing: six simulated Tabs left focus exactly where `SetFocus()` had put it, because the job has no foreground session for OS-level input to land in. `Navigate()` raises the same `wxNavigationKeyEvent` a real Tab does and works with no event loop and without `Show()`. Its one blind spot is native handling: a forward walk leaves the notebook page, lands on the tab strip, and then cycles between that and the dialog's Close button, because entering a page from the tab strip lives in `wxNotebook::MSWTranslateMessage`, which only a real `WM_KEYDOWN` reaches. So start the walk inside the page and slice at the Close button (#97).
- **Never call `ShowModal()`.** With no running event loop it blocks until the CI job times out. Construct the dialog, assert against it, `Destroy()` it.

Coverage note: `tests/`, `tests_contract/` and `tests_gui/` feed one `coverage.xml` — `tests_e2e/` contributes none, since it drives a real installed add-on rather than an in-process coverage-instrumented one. `sonar.yaml` runs a `windows_coverage` job that measures those three trees — each into its own `COVERAGE_FILE`, because a bare `pytest --cov` erases the data files it finds — and the scan job `coverage combine`s them with its own ubuntu run. `relative_files` in `.coveragerc` is what lets that work across OSes: combine remaps the Windows data's `addon\...` paths onto `addon/...`. Only `grpc_client/**` stays in `sonar.coverage.exclusions`, because no tree executes it (`tests_contract/` talks to the generated stubs directly).

## Bundled libraries

The add-on bundles native dependencies built for Windows x64 and for each Python that a supported or upcoming NVDA embeds: 3.13, and 3.15 for NVDA alpha builds. `EXTRA_PYTHON_VERSIONS` in `vendor_libs.py` lists the additional ones. They are not committed: the `vendor` dependency group in `pyproject.toml` and `uv.lock` pin them, and `lib/` is generated.

```bash
python vendor_libs.py fetch                  # install the locked libraries into lib/; run before scons or pytest
uv lock --upgrade-package <name>             # bump one (Renovate does this for you)
```

The engine binary `bin/dengjen-tts-grpc.exe` is not committed. It comes from a [dengjen](https://github.com/ZirekHQ/dengjen) release pinned in `dengjen-tts.lock`, which records the version and the sha256 of the zip, the `.proto` and each installed file:

```bash
python update_dengjen_tts.py fetch          # install the pinned release; run before scons or tests_contract/
python update_dengjen_tts.py bump [VERSION] # re-pin (default: latest stable grpc release)
```

`fetch` fails on a sha256 mismatch or on a `.dll`/`.exe` in `bin/` that it did not install, and skips the download only when every installed file matches the lock. CI caches it per `dengjen-tts.lock` via `.github/actions/fetch-dengjen-tts`. `update-dengjen-tts.yaml` runs `bump` daily, on a `dengjen-tts-release` `repository_dispatch` event, or manually. It opens a PR only when the pin changed and no PR for `chore/update-dengjen-tts-<version>` exists in any state.

## Submitting a PR

Use the pull request template. Link the issue with `Closes #N` in the PR body — GitHub will auto-close the issue when the PR merges. A PR with no issue is fine for a small fix or a translation.

**Keep a PR to one purpose.** Small PRs merge fast; large ones take weeks. Open an issue first, and wait for a reply, before a feature that is over about 500 lines or touches several subsystems (the synth driver, the global plugin and the domain layer, say).

### What CI runs on your PR

- **Build, unit tests, lint, audit and zizmor** run on every PR. The Windows leg also runs `tests_gui/`, and the e2e job drives a real NVDA.
- **SonarCloud** scans fork PRs automatically once the `Sonar fork coverage` run succeeds. A maintainer can comment `/sonar` to re-run the scan. The gate needs at least 80% coverage on new code, and cognitive complexity of at most 15 per function.
- **Performance** (`perf.yaml`): when a PR touches the audio-processing, phrase-cache, synth-driver or gRPC-adapter code, `dengjen-tts.lock`, `benchmarks/` or the workflow itself, CI benchmarks the PR head against its merge base on one runner and writes a table to the job summary. A case at 2x or slower shows a warning, and a case that crashes on the head shows as failed; a slowdown never blocks a merge. Run it yourself after `python vendor_libs.py fetch`: from your checkout run `python -m benchmarks.driver_bench . --out head.json`, then the same command with the path of a base worktree instead of `.` and `--out base.json`, then `python -m benchmarks.compare --base base.json --head head.json`. The weekly run stores `main`'s results as the `driver-bench-main` artifact. An engine bump, the weekly run and a manual run also run the Kokoro first-chunk latency test on Windows.
- **CodeRabbit** reviews are advisory. Fix a finding or reply on the thread explaining why it doesn't apply. Maintainers close bot threads that are verifiably fixed, so you don't need to chase them.
- A thread you opened is closed by its author or a maintainer, never by marking it resolved to clear the count.

A maintainer may ask a large PR that arrives without an issue to get one, or to split into smaller PRs. Splitting is usually the more useful request, because the work already exists.

### Long-running PRs

The add-on's structure changes over time, and a branch that falls behind `main` for more than about a week can become hard to rebase. A maintainer may push a rebase to your branch, or reimplement the change on current `main` and credit you in the PR. If the code has moved too far to carry forward, the PR is closed as superseded, with a note on what carries over.

Conventions used in this project:

- **Commit messages**: short imperative subject, blank line, then a body that explains *why*. Reference the relevant issue or upstream report (e.g. "Closes #5", "mirrored from upstream sonata-nvda#30").
- **PR titles**: same conventional-commits style as the lead commit (`fix:`, `feat:`, `chore:`, `docs:`), ending in the issue id (`(#12)`) or `NO_ISSUE`.
- **Branch naming**: `<type>/<issue>_<snake_case_description>` (e.g. `fix/12_synth_reset`), or `<type>/NO_ISSUE_<snake_case_description>` when no issue exists.

## Cutting a release

Maintainers only. `buildVars.py`'s `addon_version` is the single source of truth for the addon's
version.

1. Run the **Prepare release** workflow (`workflow_dispatch`, from the Actions tab), leaving
   `new_tag` blank. It computes the next semver version from Conventional Commit subjects merged
   since the last `vX.Y.Z` tag (`fix:`/etc → patch, `feat:` → minor, `!`/`BREAKING CHANGE:` →
   major, only docs/chore/style/refactor/test since the last tag means no release) and opens a PR
   bumping `buildVars.py`. For a new minor or major series it also replaces
   `.github/release-highlights.md` with a draft: the features and breaking changes since the last
   release.
2. If that file is a draft, turn it into one to four highlights for people who use the add-on, and
   delete the DRAFT comment. The `test` check fails until you do. A patch release keeps the
   highlights of its series.
3. Review and merge that PR. **This is the release gate** — merging it releases the version in the
   diff, with nothing further to confirm: [`release.yaml`](workflows/release.yaml) tags that merge
   commit `vX.Y.Z`, which calls [`build_addon.yaml`](workflows/build_addon.yaml) directly and
   publishes a GitHub Release with the `.nvda-addon`, the `.pot`, and notes from
   `gh release create --generate-notes` (scoped to the previous `vX.Y.Z(-beta.N)` tag) with the
   SHA256 appended. The highlights go at the top, and the
   [release highlights page](https://zirekhq.github.io/releases/) reads them from there.
4. **Direct-release override**: setting `new_tag` (and optionally `dry_run`) on **Prepare
   release** skips `next-version.sh`, `bump-version.sh`, and the PR entirely, and hands off
   straight to `release.yaml` for the tag/publish given in `new_tag`. Because this bypasses the PR
   review that's normally the release gate, it requires approval on the `release` environment
   (Maintainers team) before it runs. **Self-approval is currently still possible** — the
   environment's `prevent_self_review` setting hasn't been flipped to `true` yet (repo Settings,
   tracked separately, not part of any workflow file); until it is, "requires approval" means a
   click, not necessarily a second person. The override only accepts a plain `vX.Y.Z` tag, not a
   `-beta.N` prerelease — cut a beta by pushing an annotated tag directly (`git tag -a` /
   `git push`), same as before this workflow existed.

If publishing fails partway through, retry — no new tag needed either way, since the build/publish
steps re-run cleanly against the same tag:
- Same version, still current on `main`: use GitHub's "Re-run failed jobs" on the original
  `release.yaml` run (Actions tab). It re-runs just the failed job(s) against that run's own
  commit, no new dispatch needed.
- Stale version (a newer version has since bumped past it on `main`): run **Prepare release**
  again, this time from the old tag (`--ref v<old-version>` on the CLI, or pick it from the
  branch/tag dropdown in the Actions tab) with `new_tag: v<old-version>` set. This is the
  direct-release override path above. Only works for tags cut *after* this override path shipped —
  dispatching against an older tag runs *that tag's* copy of these workflow files, which won't
  have the `new_tag` input or the `workflow_call` trigger this retry path depends on.

Tag scheme: standard semver `vMAJOR.MINOR.PATCH(-beta.N)`, e.g. `v3.2.0-beta.5` for a beta or
`v3.2.0` for a stable cut — `build_addon.yaml`'s tag check accepts only these two forms, not other
prerelease labels like `-rc.N` or `-alpha.N`. The `-beta.N` portion stays in the git tag only;
`addon_version` in `buildVars.py` must remain strict three-part semver (e.g. `3.2.0`) per
`tests/test_buildvars.py`.

Historical tags `v3.2-beta.1` through `v3.2-beta.4` used a non-standard two-part scheme (no `.0`
patch component). They're left as-is — already published, already linked — but new tags use the
standard form so the previous-tag lookup can anchor against them correctly.

## Org rules

Every ZirekHQ repository follows the [org rules](https://github.com/ZirekHQ/.github/blob/main/AGENTS.md): nothing derived from eSpeak NG outside espeak-ng-oxide and the current Kurmanji data in eDeng's `edeng-kmr`, pronunciation rules and word lists in eDeng, a named source and licence for every language data file, and one owning repository per feature. The [decision records](https://github.com/ZirekHQ/.github/blob/main/docs/decisions/README.md) explain why.
