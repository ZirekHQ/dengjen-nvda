"""Per-launch bearer token for the Dengjen gRPC server.

The server only listens on loopback, but any local process can reach that port. The add-on
generates a random token for each helper it spawns, hands it over through the environment, and
sends it on every call, so only this NVDA session can use the helper.
"""

import secrets

import grpc

TOKEN_ENVIRONMENT_VARIABLE = "DENGJEN_GRPC_AUTH_TOKEN"

_TOKEN_BYTES = 32


def new_token():
    return secrets.token_urlsafe(_TOKEN_BYTES)


def with_bearer(client_call_details, token):
    metadata = grpc.aio.Metadata(*(client_call_details.metadata or ()))
    metadata.add("authorization", f"Bearer {token}")
    return client_call_details._replace(metadata=metadata)


def client_interceptors(token):
    """One interceptor per call kind, each adding the bearer header.

    The classes are built here, not at import, because the unit suite replaces grpc with a mock
    that cannot be subclassed; only the contract suite and NVDA run with the real package.
    """
    aio = grpc.aio

    class UnaryUnary(aio.UnaryUnaryClientInterceptor):
        async def intercept_unary_unary(self, continuation, details, request):
            return await continuation(with_bearer(details, token), request)

    class UnaryStream(aio.UnaryStreamClientInterceptor):
        async def intercept_unary_stream(self, continuation, details, request):
            return await continuation(with_bearer(details, token), request)

    class StreamUnary(aio.StreamUnaryClientInterceptor):
        async def intercept_stream_unary(self, continuation, details, requests):
            return await continuation(with_bearer(details, token), requests)

    class StreamStream(aio.StreamStreamClientInterceptor):
        async def intercept_stream_stream(self, continuation, details, requests):
            return await continuation(with_bearer(details, token), requests)

    return [UnaryUnary(), UnaryStream(), StreamUnary(), StreamStream()]
