"""Compresión negociada solo para respuestas grandes del snapshot nativo."""

from __future__ import annotations

from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_NATIVE_CONTENT_PATHS = frozenset({
    "/api/native",
    "/api/native/refresh",
    "/api/native/refresh/latest",
    "/api/native/gold/backtest",
})
_MINIMUM_SIZE = 4096


def _accepts_gzip(values: list[str]) -> bool:
    qualities: dict[str, float] = {}
    for value in values:
        for entry in value.split(","):
            token, *parameters = entry.split(";")
            coding = token.strip().lower()
            quality = 1.0
            for parameter in parameters:
                name, separator, raw = parameter.strip().partition("=")
                if name.strip().lower() == "q":
                    try:
                        quality = float(raw) if separator else 0.0
                    except ValueError:
                        quality = 0.0
            if coding and 0.0 <= quality <= 1.0:
                qualities[coding] = quality
            elif coding:
                qualities[coding] = 0.0
    return qualities.get("gzip", qualities.get("*", 0.0)) > 0.0


class NativeSnapshotGZip:
    """Delega la codificación a Starlette sin romper clientes sin gzip."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.compressed = GZipMiddleware(app, minimum_size=_MINIMUM_SIZE, compresslevel=3)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] not in _NATIVE_CONTENT_PATHS:
            await self.app(scope, receive, send)
            return

        async def send_with_vary(message: Message) -> None:
            if message["type"] == "http.response.start":
                fields = MutableHeaders(scope=message)
                vary = {field.strip().lower() for value in fields.getlist("vary") for field in value.split(",")}
                if "*" not in vary and "accept-encoding" not in vary:
                    fields.add_vary_header("Accept-Encoding")
            await send(message)

        headers = Headers(scope=scope)
        if _accepts_gzip(headers.getlist("accept-encoding")):
            # Starlette decide por subcadena; ya resolvimos calidad/case/wildcard.
            scoped = {**scope, "headers": [
                (key, value) for key, value in scope["headers"] if key.lower() != b"accept-encoding"
            ] + [(b"accept-encoding", b"gzip")]}
            await self.compressed(scoped, receive, send_with_vary)
        else:
            await self.app(scope, receive, send_with_vary)
