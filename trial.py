"""Run an independent MCP client against a temporary Hello installation."""

import asyncio
import json
import os
import secrets
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import httpx
from aiohttp.test_utils import TestServer

from expose import application, doors, endpoints


def initialize(version="2025-11-25", name="trial"):
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": version,
            "capabilities": {},
            "clientInfo": {"name": name, "version": "1"},
        },
    }


async def local(path, method, params):
    request = {"jsonrpc": "2.0", "id": 2, "method": method, "params": params}
    _, result = await local_exchange(path, initialize(), request)
    return result


async def local_exchange(path, *messages):
    reader, writer = await asyncio.open_unix_connection(path)
    try:
        results = []
        for msg in messages:
            writer.write(json.dumps(msg).encode() + b"\n")
            await writer.drain()
            reply = json.loads(await reader.readline())
            assert reply["id"] == msg["id"] and "result" in reply, reply
            results.append(reply["result"])
        return results
    finally:
        writer.close()
        await writer.wait_closed()


@asynccontextmanager
async def daemon(binary, root):
    keyring = root / "secret-tool"
    if not keyring.is_symlink():
        keyring.symlink_to("/usr/bin/false")
    env = {"HOME": str(root), "XDG_RUNTIME_DIR": str(root), "PATH": str(root) + ":" + os.defpath}
    for kind in ("CONFIG", "STATE", "CACHE", "DATA"):
        env["XDG_" + kind + "_HOME"] = str(root / kind.lower())
    socket = root / doors(binary)["main"]
    socket.unlink(missing_ok=True)
    process = await asyncio.create_subprocess_exec(binary, env=env)
    try:
        for _ in range(100):
            if process.returncode is not None:
                raise RuntimeError("Daemon exited")
            if socket.is_socket():
                break
            await asyncio.sleep(0.02)
        else:
            raise TimeoutError(binary.name + " did not start")
        yield process
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()


@asynccontextmanager
async def client(url, http):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with (
        streamable_http_client(url, http_client=http) as (read, write, session_id),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield session, session_id()


async def check_private_tool(session, name, arguments):
    from mcp.shared.exceptions import McpError

    try:
        await session.call_tool(name, arguments)
    except McpError as error:
        assert "no such tool" in str(error)
    else:
        raise AssertionError(f"Admin tool exposed: {name}")


def check_routes(root):
    hello = {"main": "mcp-hello.sock", "admin": "mcp-hello-admin.sock"}
    other = {"main": "mcp-other.sock"}
    site = {"hello": {"settings": True}, "other": {"settings": False}}
    binaries = [root / "hellod", root / "otherd"]
    with patch("expose.doors", side_effect=[hello, other]):
        assert endpoints(binaries, root, site) == {
            "/mcp/hello": root / hello["main"],
            "/settings/hello": root / hello["admin"],
            "/mcp/other": root / other["main"],
        }
    for selection, declarations, error in (
        (site, [other, hello], "declares the main socket for other"),
        (site, [{}], "lacks a main socket"),
        (site, [{"main": hello["main"]}], "lacks the admin socket"),
        (site, [dict(hello, admin=other["main"])], "unexpected socket"),
        (None, [hello, {"main": hello["admin"]}], "Duplicate socket"),
    ):
        with patch("expose.doors", side_effect=declarations):
            try:
                endpoints(binaries, root, selection)
            except ValueError as exc:
                assert error in str(exc), exc
            else:
                raise AssertionError(declarations)


async def trial(binary, root):
    check_routes(root)
    token = secrets.token_urlsafe()
    socket = root / doors(binary)["main"]
    headers = {"Authorization": "Bearer " + token}
    async with (
        TestServer(application({"/mcp": socket}, token)) as server,
        httpx.AsyncClient(headers=headers, trust_env=False) as http,
    ):
        url = str(server.make_url("/mcp"))
        async with daemon(binary, root):
            async with client(url, http) as (a, first), client(url, http) as (b, second):
                assert first and second and first != second
                tools = await a.list_tools()
                assert {tool.name for tool in tools.tools} == {"greet", "uptime"}
                replies = await asyncio.gather(
                    *(c.call_tool("greet", {"name": "Ada"}) for c in (a, b))
                )
                assert all(r.content[0].text == "Hello, Ada!" for r in replies)
                await check_private_tool(a, "set_greeting", {"word": "Oops"})
            assert (await http.delete(url, headers={"Mcp-Session-Id": first})).status_code == 404
        assert (await http.post(url, json=initialize())).status_code == 502
        async with daemon(binary, root):
            for version, other in (("2025-06-18", "2025-11-25"), ("2025-11-25", "2025-06-18")):
                response = await http.post(url, json=initialize(version))
                assert response.json()["result"]["protocolVersion"] == version
                key = response.headers["Mcp-Session-Id"]
                headers = {"Mcp-Session-Id": key, "MCP-Protocol-Version": other}
                assert (await http.delete(url, headers=headers)).status_code == 400
                headers["MCP-Protocol-Version"] = version
                assert (await http.delete(url, headers=headers)).status_code == 204
            assert (await http.post(url, json=initialize("unknown"))).status_code == 400
        async with daemon(binary, root), client(url, http) as (session, _):
            assert (await session.call_tool("greet", {"name": "Ada"})).content[
                0
            ].text == "Hello, Ada!"
        print("Hello, Ada! Separate sessions, admin denial, disconnect and restart passed.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        asyncio.run(trial(Path(sys.argv[1]).resolve(), Path(directory)))
