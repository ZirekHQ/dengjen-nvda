"""
Tests for the per-launch bearer token: the token itself, the client interceptors that
attach it, and the way the adapter hands it to the helper it spawns.
"""

import re
import subprocess
import types

import globalVars
import pytest
from dengjen_neural_voices.adapters import dengjen_grpc
from dengjen_neural_voices.adapters.dengjen_grpc import auth

TOKEN = "per-launch-token"


def test_new_tokens_are_unique_and_safe_in_an_authorization_header():
    tokens = {auth.new_token() for _ in range(50)}

    assert len(tokens) == 50
    assert all(re.fullmatch(r"[A-Za-z0-9_-]{43}", token) for token in tokens)


def test_the_environment_variable_matches_the_name_the_server_reads():
    assert auth.TOKEN_ENVIRONMENT_VARIABLE == "DENGJEN_GRPC_AUTH_TOKEN"


class _FakeProcess:
    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0

    def terminate(self):
        pass

    def kill(self):
        pass


@pytest.fixture
def spawn(monkeypatch, tmp_path):
    """Run start_grpc_server() with the process, log and listening port faked."""
    for name in ("DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP"):
        monkeypatch.setattr(subprocess, name, 1, raising=False)
    monkeypatch.setattr(subprocess, "ABOVE_NORMAL_PRIORITY_CLASS", 1, raising=False)
    monkeypatch.setattr(dengjen_grpc, "_vcruntime_missing", lambda: False)
    monkeypatch.setattr(dengjen_grpc, "DENGJEN_VOICES_BASE_DIR", str(tmp_path))
    monkeypatch.setattr(dengjen_grpc, "BIN_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(globalVars, "appDir", str(tmp_path), raising=False)
    monkeypatch.setattr(dengjen_grpc, "japanese_dictionary_environment", lambda *_: {})
    monkeypatch.setattr(dengjen_grpc, "_wait_for_listening_port", lambda *_: 4321)
    monkeypatch.setattr(dengjen_grpc, "_clear_saved_server_state", lambda: None)
    for name in (
        "GRPC_SERVER_PROCESS",
        "SERVER_LOG_HANDLE",
        "DENGJEN_GRPC_SERVER_PORT",
        "DENGJEN_GRPC_AUTH_TOKEN",
    ):
        monkeypatch.setattr(dengjen_grpc, name, None)
    for name in (
        "DENGJEN_GRPC_SERVER_PORT",
        "GRPC_SERVER_PROCESS",
        "DENGJEN_GRPC_AUTH_TOKEN",
    ):
        monkeypatch.delattr(globalVars, name, raising=False)
    launches = []

    def fake_popen(**kwargs):
        launches.append(kwargs)
        return _FakeProcess()

    monkeypatch.setattr(dengjen_grpc.subprocess, "Popen", fake_popen)
    yield types.SimpleNamespace(launches=launches)
    for name in (
        "DENGJEN_GRPC_SERVER_PORT",
        "GRPC_SERVER_PROCESS",
        "DENGJEN_GRPC_AUTH_TOKEN",
    ):
        monkeypatch.delattr(globalVars, name, raising=False)


def test_the_helper_is_launched_with_a_fresh_token_in_its_environment(spawn):
    assert dengjen_grpc.start_grpc_server()

    (launch,) = spawn.launches
    token = launch["env"]["DENGJEN_GRPC_AUTH_TOKEN"]
    assert token == dengjen_grpc.DENGJEN_GRPC_AUTH_TOKEN
    assert token == globalVars.DENGJEN_GRPC_AUTH_TOKEN


def test_each_launch_gets_its_own_token(spawn, monkeypatch):
    dengjen_grpc.start_grpc_server()
    first = dengjen_grpc.DENGJEN_GRPC_AUTH_TOKEN
    monkeypatch.delattr(globalVars, "GRPC_SERVER_PROCESS")

    dengjen_grpc.start_grpc_server()

    assert dengjen_grpc.DENGJEN_GRPC_AUTH_TOKEN != first


def test_a_saved_helper_is_reused_with_the_token_it_was_launched_with(spawn):
    dengjen_grpc.start_grpc_server()
    token = dengjen_grpc.DENGJEN_GRPC_AUTH_TOKEN
    dengjen_grpc.DENGJEN_GRPC_AUTH_TOKEN = None

    assert dengjen_grpc.start_grpc_server()

    assert len(spawn.launches) == 1
    assert dengjen_grpc.DENGJEN_GRPC_AUTH_TOKEN == token


def test_forgetting_the_saved_helper_forgets_its_token(monkeypatch):
    monkeypatch.undo()
    globalVars.DENGJEN_GRPC_AUTH_TOKEN = TOKEN

    dengjen_grpc._clear_saved_server_state()

    assert not hasattr(globalVars, "DENGJEN_GRPC_AUTH_TOKEN")


def test_the_channel_carries_interceptors_only_when_a_token_exists(monkeypatch):
    monkeypatch.setattr(dengjen_grpc, "DENGJEN_GRPC_AUTH_TOKEN", None)
    assert dengjen_grpc._channel_interceptors() is None

    seen = []
    monkeypatch.setattr(
        dengjen_grpc, "client_interceptors", lambda token: seen.append(token) or ["i"]
    )
    monkeypatch.setattr(dengjen_grpc, "DENGJEN_GRPC_AUTH_TOKEN", TOKEN)
    assert dengjen_grpc._channel_interceptors() == ["i"]
    assert seen == [TOKEN]
