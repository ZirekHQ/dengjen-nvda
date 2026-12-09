import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import support

_missing = [str(p) for p in support.REQUIRED_LEGACY if not p.is_file()]
if _missing:
    raise pytest.UsageError(f"legacy source missing: {', '.join(_missing)}")

support.install_stubs()


def _load(name, tmp_path):
    support.UI.reset()
    support.LOG.records.clear()
    support.CONFIG["hosting"].clear()
    return support.load(name, tmp_path / "root")


@pytest.fixture(params=["legacy", "new"])
def kk(request, tmp_path):
    return _load(request.param, tmp_path)


@pytest.fixture
def new_kk(tmp_path):
    return _load("new", tmp_path)


def _serve(env, monkeypatch, answer):
    fake = support.FakeRedirects(answer)
    monkeypatch.setattr(env.mod, "follow_redirects", fake)
    return fake


def _pin(env, monkeypatch, relative_path, content):
    monkeypatch.setitem(
        env.mod.KOKORO_SHA256, relative_path, support.sha256_hex(content)
    )


@pytest.fixture
def serve(monkeypatch):
    """serve(env, answer) replaces follow_redirects; `answer(path)` returns a FakeResponse."""
    return lambda env, answer: _serve(env, monkeypatch, answer)


@pytest.fixture
def pin(monkeypatch):
    return lambda env, path, content: _pin(env, monkeypatch, path, content)


@pytest.fixture
def serve_all(monkeypatch):
    """Pin every file to a small fake body and serve it, with optional per-path overrides."""

    def start(env, overrides=None):
        for path in support.PATHS:
            _pin(env, monkeypatch, path, support.body_for(path))
        bodies = overrides or {}
        return _serve(
            env,
            monkeypatch,
            lambda path: support.FakeResponse(bodies.get(path, support.body_for(path))),
        )

    return start


@pytest.fixture
def downloaded(tmp_path):
    """The result dict of a finished download, every file holding b"new:<key>"."""
    result = {}
    for key in support.RESULT_KEYS:
        path = tmp_path / "downloaded" / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"new:{key}".encode())
        result[key] = path
    return result
