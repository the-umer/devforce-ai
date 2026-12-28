"""A small CONNECT proxy: dependency installs can reach package registries and nothing else."""

from __future__ import annotations

import asyncio
import contextlib
import os

DEFAULT_HOSTS = (
    "pypi.org,files.pythonhosted.org,registry.npmjs.org,"
    "registry-1.docker.io,auth.docker.io,production.cloudflare.docker.com,"
    "production.cloudfront.docker.com,docker-images-prod.6aa30f8b08e16409b46e0173d6de2f56.r2.cloudflarestorage.com"
)
ALLOWED = {
    h.strip().lower() for h in os.environ.get("EGRESS_ALLOWED_HOSTS", DEFAULT_HOSTS).split(",") if h.strip()
}


def is_allowed(target: str) -> bool:
    host, _, port = target.rpartition(":")
    return port == "443" and host.lower().rstrip(".") in ALLOWED


async def _pump(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(ConnectionError, asyncio.IncompleteReadError):
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    with contextlib.suppress(ConnectionError):
        writer.close()


async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)
        method, target, _ = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ", 2)
        if method != "CONNECT" or not is_allowed(target):
            print(f"refused {method} {target}", flush=True)
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            return
        host, _, port = target.rpartition(":")
        upstream_reader, upstream_writer = await asyncio.wait_for(
            asyncio.open_connection(host, int(port)), 15
        )
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await writer.drain()
        await asyncio.gather(_pump(reader, upstream_writer), _pump(upstream_reader, writer))
    except (
        TimeoutError,
        OSError,
        ValueError,
        asyncio.IncompleteReadError,
        asyncio.LimitOverrunError,
    ) as error:
        print(f"failed: {error}", flush=True)
    finally:
        with contextlib.suppress(ConnectionError):
            writer.close()


async def main() -> None:
    server = await asyncio.start_server(handle, "0.0.0.0", int(os.environ.get("EGRESS_PORT", "3128")))  # noqa: S104
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
