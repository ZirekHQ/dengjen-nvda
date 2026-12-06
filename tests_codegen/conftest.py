import pytest

from tests.build_tools.grpc_support import RealRepo


@pytest.fixture
def real_repo(tmp_path, monkeypatch):
    return RealRepo(tmp_path, monkeypatch)
