# gp/voice_manager characterization tests

Every test taking the `impl` fixture runs twice: `[legacy]` loads
`legacy/dengjen-nvda/addon/globalPlugins/dengjen_tts_global_plugin/voice_manager*.py`, `[new]` loads
`src/main/voice_manager.py` (+ `voice_manager_logic.py`; override the folder with `VOICE_MANAGER_IMPL`).
A missing implementation fails the test, never skips it. Sibling modules, NVDA and wx are fakes in
`support.py` (plain recording classes, no MagicMock bases); `gui.messageBox` answers come from
`STATE.box_results` and every box is recorded in `STATE.boxes`.

Run (from `modernized/dengjen-nvda/gp_voice_manager.py`):

    uv run --python 3.13 --with pytest pytest -k legacy -q      # oracle, must be green
    uv run --python 3.13 --with pytest pytest -q                # legacy + new + intended_change

The summary line `equivalence cases executed: N` counts passed tests; zero means nothing was proven.
`test_rule062_replace_confirmation.py` is `@pytest.mark.intended_change`: new only, fails on legacy by design.

Add a case: write `def test_rule0NN_...(impl)`, set `support.STATE` fields (voices, synth, box_results,
install_behavior ...), drive the public names of `impl`, assert on `STATE` and the fake widgets.
