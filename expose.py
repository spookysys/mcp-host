"""Relay MCP requests to explicitly selected single-user daemons."""

import argparse
import asyncio
import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path

from aiohttp import WSMsgType, web

from host import read, services, settings_doors, unique
from transport import bridge, peer_uid

PROTOCOLS = ("2025-11-25", "2025-06-18")


def doors(binary):
    output = subprocess.check_output([binary, "--doors"], text=True, timeout=5)
    result = {}
    for line in output.splitlines():
        door, socket, *_ = line.split("\t")
        if door in result or not re.fullmatch(r"mcp-[a-zA-Z0-9_-]+", socket):
            raise ValueError("Invalid door declaration")
        result[door] = socket + ".sock"
    return result


class Session:
    def __init__(self, reader, writer, version):
        self.version = version
        self.reader = reader
        self.writer = writer
        self.lock = asyncio.Lock()
        self.last = time.monotonic()

    async def exchange(self, message):
        # A daemon can send status notifications before the reply.
        async with self.lock:
            self.writer.write(json.dumps(message).encode() + b"\n")
            await self.writer.drain()
            if "id" not in message:
                return None
            while True:
                line = await self.reader.readline()
                if not line:
                    raise ConnectionError
                reply = json.loads(line)
                if not isinstance(reply, dict):
                    raise TypeError
                if "id" in reply:
                    if reply["id"] != message["id"]:
                        raise ValueError
                    return reply


class Gateway:
    def __init__(self, socket):
        self.socket = socket
        self.sessions = {}

    def close(self, key):
        session = self.sessions.pop(key, None)
        if session:
            session.writer.close()

    async def lifetime(self, app):
        async def expire():
            while True:
                await asyncio.sleep(30)
                for key, session in list(self.sessions.items()):
                    if session.reader.at_eof() or time.monotonic() - session.last > 300:
                        self.close(key)

        task = asyncio.create_task(expire())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            for key in list(self.sessions):
                self.close(key)

    async def handle(self, request):
        key = request.headers.get("Mcp-Session-Id")
        if key is not None and key not in self.sessions:
            raise web.HTTPNotFound()
        header = request.headers.get("MCP-Protocol-Version")
        if key and header is not None and header != self.sessions[key].version:
            raise web.HTTPBadRequest()
        if request.method == "DELETE":
            if not key:
                raise web.HTTPBadRequest()
            self.close(key)
            return web.Response(status=204)
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            msg = json.loads(await request.read(), object_pairs_hook=unique)
        except (ValueError, RecursionError):
            raise web.HTTPBadRequest()
        if (
            not isinstance(msg, dict)
            or msg.get("jsonrpc") != "2.0"
            or not isinstance(msg.get("method"), str)
            or ("id" in msg and type(msg["id"]) not in (str, int))
        ):
            raise web.HTTPBadRequest()
        first = msg["method"] == "initialize"
        if first:
            params = msg.get("params")
            if (
                key
                or "id" not in msg
                or not isinstance(params, dict)
                or params.get("protocolVersion") not in PROTOCOLS
                or (header is not None and header != params["protocolVersion"])
            ):
                raise web.HTTPBadRequest()
            # A remote client name cannot prove that the person approved a call.
            params["clientInfo"] = {"name": "mcp-expose", "version": "1"}
            key = secrets.token_urlsafe(32)
        elif not key:
            raise web.HTTPBadRequest()
        try:
            async with asyncio.timeout(150):
                if first:
                    pair = await asyncio.open_unix_connection(self.socket, limit=8 << 20)
                    if len(self.sessions) >= 64:
                        pair[1].close()
                        raise web.HTTPServiceUnavailable()
                    self.sessions[key] = Session(*pair, params["protocolVersion"])
                session = self.sessions.get(key)
                if session is None:
                    raise web.HTTPNotFound()
                session.last = time.monotonic()
                reply = await session.exchange(msg)
        except (OSError, ValueError, RecursionError, TypeError):
            self.close(key)
            raise web.HTTPBadGateway(text="Backend unavailable. Reconnect before the next request.")
        except asyncio.CancelledError:
            self.close(key)
            raise
        if reply is None:
            return web.Response(status=202)
        headers = {}
        if first:
            if (
                isinstance(reply.get("result"), dict)
                and reply["result"].get("protocolVersion") == session.version
            ):
                headers["Mcp-Session-Id"] = key
            else:
                self.close(key)
                if "error" not in reply:
                    raise web.HTTPBadGateway(text="Unsupported backend protocol")
        return web.json_response(reply, headers=headers)


def settings(socket):
    async def connect(request):
        reader, writer = await asyncio.open_unix_connection(socket, limit=8 << 20)
        ws = web.WebSocketResponse()
        try:
            await ws.prepare(request)

            async def incoming():
                async for msg in ws:
                    if msg.type != WSMsgType.TEXT:
                        return
                    body = json.loads(msg.data)
                    if not isinstance(body, dict):
                        return
                    if body.get("method") == "initialize":
                        params = body.get("params")
                        if not isinstance(params, dict):
                            return
                        params["clientInfo"] = {"name": "hosted-settings", "version": "1"}
                    writer.write(json.dumps(body).encode() + b"\n")
                    await writer.drain()

            async def outgoing():
                while line := await reader.readline():
                    await ws.send_str(line.decode())

            await bridge(incoming(), outgoing())
            await ws.close()
            return ws
        finally:
            writer.close()

    return connect


def application(endpoints, token=None, proxy_uid=None):
    if (token is None) == (proxy_uid is None):
        raise ValueError("Select exactly one access method")

    @web.middleware
    async def private(request, handler):
        if proxy_uid is not None:
            if peer_uid(request.transport) != proxy_uid:
                raise web.HTTPForbidden()
        else:
            host, port = request.transport.get_extra_info("sockname")
            if request.host != f"{host}:{port}" or "Origin" in request.headers:
                raise web.HTTPForbidden()
            auth = request.headers.get("Authorization", "").encode()
            if not secrets.compare_digest(auth, b"Bearer " + token.encode()):
                raise web.HTTPUnauthorized(headers={"WWW-Authenticate": "Bearer"})
        return await handler(request)

    app = web.Application(middlewares=[private])
    for path, socket in endpoints.items():
        if path.startswith("/settings/"):
            if proxy_uid is None:
                continue
            app.router.add_get(path, settings(socket))
            continue
        gateway = Gateway(socket)
        app.cleanup_ctx.append(gateway.lifetime)
        for method in ("POST", "DELETE"):
            app.router.add_route(method, path, gateway.handle)
    return app


def endpoints(binaries, runtime, selected=None):
    routes = {}
    sockets = set()
    for binary in binaries:
        names = doors(binary.resolve())
        if "main" not in names:
            raise ValueError(f"{binary} lacks a main socket")
        name = names["main"].removeprefix("mcp-").removesuffix(".sock")
        if selected is not None and binary.name != name + "d":
            raise ValueError(f"{binary} declares the main socket for {name}")
        for door, socket in names.items():
            suffix = "" if door == "main" else "-" + door
            if socket != f"mcp-{name}{suffix}.sock":
                raise ValueError(f"{binary} declares an unexpected socket for {door}: {socket}")
            if socket in sockets:
                raise ValueError(f"Duplicate socket: {socket}")
            sockets.add(socket)
        routes["/mcp/" + name] = runtime / names["main"]
        if selected is not None:
            for door in settings_doors(selected[name]):
                if door not in names:
                    raise ValueError(f"{binary} lacks the {door} socket")
                path = "/settings/" + name + ("/main" if door == "main" else "")
                routes[path] = runtime / names[door]
    return routes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="mcp-expose", description=__doc__)
    parser.add_argument("binary", type=Path, nargs="*")
    parser.add_argument("--site", type=Path)
    parser.add_argument("--bin-dir", type=Path, default=Path.home() / ".local/libexec/mcp")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--proxy-uid", type=int)
    parser.add_argument("--socket", type=Path)
    args = parser.parse_args()
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    try:
        if args.site and not args.binary:
            selected = services(read(args.site))
            binaries = [args.bin_dir / (name + "d") for name in selected]
            routes = endpoints(binaries, runtime, selected)
        elif args.binary and not args.site:
            routes = endpoints(args.binary, runtime)
        else:
            parser.error("Select binaries or a site")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        parser.error(str(error))
    if args.check:
        for path, target in routes.items():
            print(path, target.name)
        raise SystemExit
    if args.socket and args.proxy_uid is not None:
        app = application(routes, proxy_uid=args.proxy_uid)
        web.run_app(app, path=str(args.socket), access_log=None)
    elif not args.socket and args.proxy_uid is None:
        token = os.environ["MCP_TRIAL_TOKEN"]
        if len(token) < 32:
            parser.error("Use a random trial token of at least 32 characters")
        web.run_app(application(routes, token), host="127.0.0.1", port=args.port, access_log=None)
    else:
        parser.error("Supply --socket and --proxy-uid together")
