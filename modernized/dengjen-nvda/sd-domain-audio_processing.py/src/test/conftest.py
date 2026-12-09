import importlib.util
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
IMPL_DIR = Path(os.environ.get("IMPL_DIR") or HERE.parents[1] / "main").resolve()
SOURCE = IMPL_DIR / "audio_processing.py"

if not SOURCE.is_file():
    raise pytest.UsageError(f"no audio_processing.py in {IMPL_DIR}")

# Loading the legacy module must not leave a __pycache__ beside it.
sys.dont_write_bytecode = True


def _load():
    spec = importlib.util.spec_from_file_location("audio_processing_under_test", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE = _load()


@pytest.fixture
def make():
    return MODULE.AudioStreamProcessor
