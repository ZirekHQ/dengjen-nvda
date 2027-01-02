"""RULE-045 (bearer token on every call) and RULE-046 (channel reuse)."""

import asyncio

import pytest

from tests.dengjen_grpc.support import CallDetails, FakeProcess, listening


def init(vm):
    vm.initialize().result(timeout=10)


def relaunch(vm, world, port):
    """The engine died and a new helper comes up on `port`."""
    world.popen.instances[-1].die(1)
    world.popen.scripts = [listening(port)]
    init(vm)


# ---- RULE-045


def call_kinds(channel):
    by_name = {}
    for interceptor in channel.interceptors:
        for name in dir(interceptor):
            if name.startswith("intercept_"):
                by_name[name] = interceptor
    return by_name


def run_interceptor(interceptor, name, details):
    seen = []

    async def continuation(new_details, payload):
        seen.append(new_details)
        return "result"

    result = asyncio.run(getattr(interceptor, name)(continuation, details, "payload"))
    assert result == "result"
    return seen[0]


ALL_KINDS = [
    "intercept_unary_unary",
    "intercept_unary_stream",
    "intercept_stream_unary",
    "intercept_stream_stream",
]


def test_rule045_channel_gets_one_interceptor_per_call_kind(vm, world):
    init(vm)
    assert sorted(call_kinds(world.channels[0])) == sorted(ALL_KINDS)
    assert len(world.channels[0].interceptors) == 4


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_rule045_every_call_kind_adds_bearer_header(vm, world, kind):
    init(vm)
    interceptor = call_kinds(world.channels[0])[kind]
    details = CallDetails("/svc/Method", 5.0, None, None, None)
    sent = run_interceptor(interceptor, kind, details)
    assert list(sent.metadata) == [("authorization", "Bearer fake-token-AAAA")]
    assert sent.method == "/svc/Method"
    assert sent.timeout == 5.0


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_rule045_existing_metadata_is_kept_before_the_header(vm, world, kind):
    init(vm)
    interceptor = call_kinds(world.channels[0])[kind]
    details = CallDetails("/svc/Method", None, (("x-trace", "fake-1"),), None, None)
    sent = run_interceptor(interceptor, kind, details)
    assert list(sent.metadata) == [
        ("x-trace", "fake-1"),
        ("authorization", "Bearer fake-token-AAAA"),
    ]


def test_rule045_each_launch_uses_its_own_token(vm, world):
    init(vm)
    relaunch(vm, world, 50124)
    kind = "intercept_unary_unary"
    interceptor = call_kinds(world.channels[1])[kind]
    sent = run_interceptor(interceptor, kind, CallDetails("/m", None, None, None, None))
    assert list(sent.metadata) == [("authorization", "Bearer fake-token-BBBB")]


def test_rule045_reused_engine_without_token_builds_channel_without_interceptors(
    vm, world
):
    world.globalVars.DENGJEN_GRPC_SERVER_PORT = 50001
    world.globalVars.GRPC_SERVER_PROCESS = FakeProcess({})
    world.globalVars.DENGJEN_GRPC_TLS_CERT = b"fake-saved-certificate"
    init(vm)
    assert world.channels[0].interceptors is None


# ---- RULE-046


def test_rule046_first_initialize_builds_channel_to_loopback_without_proxy(vm, world):
    init(vm)
    (channel,) = world.channels
    assert channel.target == "127.0.0.1:50123"
    assert channel.options == (("grpc.enable_http_proxy", 0),)
    assert vm.CHANNEL is channel
    assert vm.CHANNEL_PORT == 50123
    assert vm.CHANNEL_AUTH_TOKEN == "fake-token-AAAA"
    assert vm.DENGJEN_GRPC_SERVICE.channel is channel


def test_rule046_matching_loop_port_and_token_reuse_the_channel(vm, world):
    init(vm)
    init(vm)
    assert len(world.channels) == 1
    assert world.channels[0].closed is False
    assert len(world.popen.instances) == 1


def test_rule046_different_port_rebuilds_channel_and_closes_old_one(vm, world):
    init(vm)
    relaunch(vm, world, 50124)
    assert len(world.channels) == 2
    assert world.channels[0].closed is True
    assert world.channels[1].target == "127.0.0.1:50124"
    assert vm.CHANNEL is world.channels[1]
    assert vm.CHANNEL_PORT == 50124


def test_rule046_new_helper_on_the_same_port_rebuilds_channel(vm, world):
    init(vm)
    relaunch(vm, world, 50123)
    assert len(world.channels) == 2
    assert world.channels[0].closed is True
    assert world.channels[1].target == "127.0.0.1:50123"
    assert vm.CHANNEL_AUTH_TOKEN == "fake-token-BBBB"
    assert vm.DENGJEN_GRPC_SERVICE.channel is world.channels[1]


def test_rule046_channel_on_another_loop_is_rebuilt(vm, world):
    init(vm)
    other = asyncio.new_event_loop()
    try:
        world.channels[0]._loop = other
        init(vm)
    finally:
        other.close()
    assert len(world.channels) == 2
    assert world.channels[0].closed is True


def test_rule046_channel_whose_loop_is_not_running_is_rebuilt(vm, world):
    init(vm)
    idle = asyncio.new_event_loop()
    try:
        world.aio.ENGINE.event_loop = idle
        world.channels[0]._loop = idle
        init(vm)
    finally:
        idle.close()
    assert len(world.channels) == 2


def test_rule046_channel_without_loop_attribute_is_rebuilt(vm, world):
    init(vm)
    del world.channels[0]._loop
    init(vm)
    assert len(world.channels) == 2


def test_rule046_stale_channel_close_failure_is_logged_and_channel_still_rebuilt(
    vm, world
):
    init(vm)
    world.channel_close_error = RuntimeError("boom")
    relaunch(vm, world, 50124)
    assert len(world.channels) == 2
    assert world.log.has("debug", "Failed to close the stale GRPC channel")


def test_rule046_failed_launch_raises_runtime_error(vm, world):
    world.popen.error = OSError("spawn failed")
    with pytest.raises(RuntimeError, match="Failed to start the Dengjen GRPC server"):
        init(vm)
    assert world.channels == []


def test_rule046_initialize_reaps_stale_helpers_off_loop_with_exe_path(vm, world):
    init(vm)
    assert (vm._reap_if_needed, (world.exe,)) not in world.executor_calls
    assert world.psutil_calls[0] == ("process_iter", ["name", "exe"])
