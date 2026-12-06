import pytest

from tests.build_tools.tts_support import Github, Install


@pytest.fixture
def install(tmp_path, monkeypatch):
    return Install(tmp_path, monkeypatch)


@pytest.fixture
def github(monkeypatch):
    return Github(monkeypatch)
