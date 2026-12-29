---
name: winvm
description: Run the Windows-only suites (tests_contract, tests_gui, tests_e2e, latency) or the unit suite on Windows in a disposable guest on the Linux dev host. Use when a change needs a Windows result before CI, or when the guest must be rebuilt from scratch.
---

# Run test suites in the disposable Windows guest

Every run starts from the same read-only base disk and throws its changes away.
The base is built without manual steps from the inputs that `scripts/winvm/winvm.toml`
and `scripts/winvm/guest/` pin.

## Run

Run from the root of the checkout under test. The host needs `/dev/kvm`,
`docker` (Engine 28.3.3 or newer), `git`, `qemu-img` and `uv`.

```bash
python3 -m scripts.winvm rebuild                      # build or replace the base, about 16 minutes
python3 -m scripts.winvm test unit                    # tests/
python3 -m scripts.winvm test gui                     # tests_gui/
python3 -m scripts.winvm test contract                # tests_contract/
python3 -m scripts.winvm test latency                 # only the latency contract
python3 -m scripts.winvm test e2e -k settings -s      # tests_e2e/, with any pytest options
python3 -m scripts.winvm test contract --cpu Nehalem  # on a processor without AVX
python3 -m scripts.winvm up                           # a clean guest to look at
python3 -m scripts.winvm down                         # stop it and delete its disk
python3 -m scripts.winvm destroy [--iso]              # delete the guest and its base
```

- `up` builds the base when there is none. `test` refuses without a base.
- `up` shows the guest's screen at `http://127.0.0.1:8006`. The host cannot send it
  jobs, and `test` refuses until `down`.
- A path inside the suite's directory replaces the whole suite: `test unit tests/test_async_engine.py`.
  A path that is the value of an option such as `--deselect` or `--ignore` does not.
- `--cpu` takes a QEMU processor model; the default is the host's processor. Choose a model
  without AVX to find code that needs AVX or AVX2. A model with AVX but without AVX2 proves
  nothing on a host with AVX2: the guest hides the flag, but the instructions still run.
- Uncommitted and untracked files run too, so a throwaway probe test needs no commit.
- `test` fetches the pinned binaries and builds the add-on bundle first. It deletes older
  `dengjen_neural_voices-*.nvda-addon` files in the checkout's root.
- All data is in `~/.local/share/dengjen-winvm/`. The last job's output is `last.log`
  there; a job that did not finish leaves no `last.log`. A run that stops before its job
  starts keeps the older one.

## Exit codes

| Code | Meaning |
|------|---------|
| 2 with a `winvm:` line | the tool refused or the guest failed; no test result |
| 128 + signal | the run was stopped; the guest is removed, unless a line says `the cleanup failed` |
| any other code from `test` | pytest's own code, normally 0 to 5; 1 is a failed test, or a crash of pytest's process in the guest |

A code 2 without a `winvm:` line comes from pytest (a collection error or an interruption).

## When the base is refused

- **Other inputs**: a pinned input or guest file changed. Run `rebuild`.
- **Age**: Windows is a 90-day evaluation edition. The tool warns from day 75 and
  refuses from day 85. Run `rebuild`.
- **`without root certificates`** during a build: the guest had no network. Tests that
  download files may fail until a `rebuild` with a network.

A failed or interrupted `rebuild` keeps the old base.

When a unit test asks to regenerate `scripts/winvm/guest/requirements.lock`, a pin in
`requirements-test*.txt` changed. Run the `uv pip compile` command from the head of that file, then `rebuild`.

## Results

- When this guest and Windows CI disagree, trust Windows CI. The guest runs Windows 11
  LTSC, and CI runs Windows Server.
- `contract` and `latency` refuse to start above 10% host CPU pressure. Wait for a
  quiet host. When the kernel gives no pressure data, the tool only warns.
- A whole run of all suites peaked at 4.1 GiB of host memory.
- First-chunk latency on the maintainer's host, 20 samples in two runs on 2026-12-29.
  VMware numbers do not transfer.

| Text | Median | Slowest | Test ceiling |
|------|--------|---------|--------------|
| 1 word | 20 ms | 30 ms | 112 ms |
| 3 words | 41 ms | 78 ms | 219 ms |
| 8 words | 70 ms | 170 ms | 235 ms |
| Kokoro sentence | 373 ms | 452 ms | 1700 ms |
