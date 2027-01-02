"""The add-on talks TLS to its helper and trusts only that launch's certificate."""

import ssl

from tests.dengjen_grpc.support import (
    FAKE_CERTIFICATE_DER,
    FakeProcess,
    certificate_line,
    listening,
)

PEM = ssl.DER_cert_to_PEM_cert(FAKE_CERTIFICATE_DER).encode()


def init(vm):
    vm.initialize().result(timeout=10)


def save_engine(world, certificate):
    process = FakeProcess({})
    world.globalVars.DENGJEN_GRPC_SERVER_PORT = 50001
    world.globalVars.GRPC_SERVER_PROCESS = process
    world.globalVars.DENGJEN_GRPC_AUTH_TOKEN = "fake-token-SAVED"
    if certificate is not None:
        world.globalVars.DENGJEN_GRPC_TLS_CERT = certificate
    return process


def test_the_helper_is_asked_to_generate_a_certificate(vm, world):
    vm.start_grpc_server()
    env = world.popen.instances[0].kwargs["env"]
    assert env["DENGJEN_GRPC_TLS_EPHEMERAL"] == "1"


def test_inherited_certificate_files_do_not_reach_the_helper(vm, world, monkeypatch):
    monkeypatch.setenv("DENGJEN_GRPC_TLS_CERT", "cert.pem")
    monkeypatch.setenv("DENGJEN_GRPC_TLS_KEY", "key.pem")
    vm.start_grpc_server()
    env = world.popen.instances[0].kwargs["env"]
    assert "DENGJEN_GRPC_TLS_CERT" not in env
    assert "DENGJEN_GRPC_TLS_KEY" not in env


def test_the_channel_trusts_only_the_printed_certificate(vm, world):
    init(vm)
    (channel,) = world.channels
    assert channel.credentials.root_certificates == PEM


def test_a_helper_that_prints_no_certificate_is_killed(vm, world):
    world.popen.scripts = [b"DENGJEN_GRPC_LISTENING port=50123\n"]
    assert vm.start_grpc_server() is False
    (process,) = world.popen.instances
    assert process.killed is True
    assert vm.DENGJEN_GRPC_SERVER_PORT is None
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_SERVER_PORT")
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_TLS_CERT")


def test_a_saved_helper_is_reused_with_its_certificate(vm, world):
    save_engine(world, PEM)
    init(vm)
    assert world.popen.instances == []
    assert world.channels[0].credentials.root_certificates == PEM


def test_a_saved_helper_without_a_certificate_is_not_reused(vm, world):
    save_engine(world, None)
    vm.start_grpc_server()
    assert len(world.popen.instances) == 1


def test_a_relaunch_trusts_the_new_certificate(vm, world):
    init(vm)
    world.popen.instances[-1].die(1)
    second = b"fake-certificate-B"
    world.popen.scripts = [listening(50123, certificate=certificate_line(second))]
    init(vm)
    assert world.channels[1].credentials.root_certificates == (
        ssl.DER_cert_to_PEM_cert(second).encode()
    )
