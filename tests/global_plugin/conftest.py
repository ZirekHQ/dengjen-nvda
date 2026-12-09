"""Fixtures that load the global plugin package over fake NVDA and wx modules."""

import pytest

from tests.global_plugin import support


@pytest.fixture
def load_env(monkeypatch):
    def load(secure=False):
        env = support.Env()
        env.app_args.secure = secure
        return support.load(monkeypatch, env)

    return load


@pytest.fixture
def env(load_env):
    return load_env()
