import pytest

from tests.build_tools.grpc_support import Repo
from tests.build_tools.tts_support import Github, Install


@pytest.fixture
def repo(tmp_path, monkeypatch):
    return Repo(tmp_path, monkeypatch)


@pytest.fixture
def install(tmp_path, monkeypatch):
    return Install(tmp_path, monkeypatch)


@pytest.fixture
def github(monkeypatch):
    return Github(monkeypatch)
