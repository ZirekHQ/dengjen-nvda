"""
Contract test for the bearer-token client interceptors against a real gRPC server.

tests/ replaces grpc with a mock, so it cannot subclass the interceptor base classes; this is
where they run against the real package. The server is in-process: it records the
`authorization` header of every call kind, which matches the bearer check in dengjen-tts-grpc.exe.
"""

import asyncio
import sys

import pytest

if sys.platform != "win32":
    pytest.skip("the vendored grpc build is Windows-only", allow_module_level=True)

import grpc
from auth import client_interceptors, with_bearer

TOKEN = "per-launch-token"


@pytest.mark.parametrize(
    "existing", [None, (), (("x-request", "1"),), grpc.aio.Metadata(("x-request", "1"))]
)
def test_the_bearer_header_joins_whatever_metadata_the_call_already_has(existing):
    details = grpc.aio.ClientCallDetails("/svc/Method", 5.0, existing, None, None)

    authorized = with_bearer(details, TOKEN)

    pairs = list(authorized.metadata)
    assert ("authorization", f"Bearer {TOKEN}") in pairs
    assert len(pairs) == len(list(existing or ())) + 1
    assert authorized.method == "/svc/Method"
    assert authorized.timeout == 5.0


def _handlers(seen):
    def record(context):
        seen.append(dict(context.invocation_metadata()).get("authorization"))

    async def unary_unary(request, context):
        record(context)
        return request

    async def unary_stream(request, context):
        record(context)
        yield request

    async def stream_unary(request_iterator, context):
        record(context)
        return b"".join([chunk async for chunk in request_iterator])

    async def stream_stream(request_iterator, context):
        record(context)
        async for chunk in request_iterator:
            yield chunk

    return {
        "UnaryUnary": grpc.unary_unary_rpc_method_handler(unary_unary),
        "UnaryStream": grpc.unary_stream_rpc_method_handler(unary_stream),
        "StreamUnary": grpc.stream_unary_rpc_method_handler(stream_unary),
        "StreamStream": grpc.stream_stream_rpc_method_handler(stream_stream),
    }


async def _call_every_kind(channel):
    async def requests():
        yield b"c"

    await channel.unary_unary("/test.Svc/UnaryUnary")(b"a")
    async for _ in channel.unary_stream("/test.Svc/UnaryStream")(b"b"):
        pass
    await channel.stream_unary("/test.Svc/StreamUnary")(requests())
    async for _ in channel.stream_stream("/test.Svc/StreamStream")(requests()):
        pass


def _headers_seen_by_a_server(interceptors):
    seen = []

    async def run():
        server = grpc.aio.server()
        server.add_generic_rpc_handlers(
            (grpc.method_handlers_generic_handler("test.Svc", _handlers(seen)),)
        )
        port = server.add_insecure_port("127.0.0.1:0")
        await server.start()
        channel = grpc.aio.insecure_channel(
            f"127.0.0.1:{port}", interceptors=interceptors
        )
        try:
            await _call_every_kind(channel)
        finally:
            await channel.close()
            await server.stop(None)

    asyncio.run(run())
    return seen


def test_every_call_kind_reaches_the_server_with_the_bearer_header():
    seen = _headers_seen_by_a_server(client_interceptors(TOKEN))

    assert seen == [f"Bearer {TOKEN}"] * 4


def test_without_the_interceptors_no_call_carries_the_header():
    seen = _headers_seen_by_a_server(None)

    assert seen == [None] * 4
