"""Use synthetic Botparty and Signal data with the installed suite binaries."""

import asyncio
import secrets
import shutil
import sys
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path

import httpx
from aiohttp.test_utils import TestServer

from expose import application, endpoints
from trial import client, daemon, initialize, local, local_exchange


async def check_discovery(root, server, http):
    url = str(server.make_url("/mcp/gdrive"))
    init = initialize()
    listing = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
    welcome, direct = await local_exchange(root / "mcp-gdrive.sock", init, listing)
    response = await http.post(url, json=init)
    instructions = response.json()["result"]["instructions"]
    assert instructions == welcome["instructions"]
    assert "update_cell" in instructions and "upload_file" not in instructions
    headers = {"Mcp-Session-Id": response.headers["Mcp-Session-Id"]}
    remote = (await http.post(url, headers=headers, json=listing)).json()["result"]
    assert remote == direct
    names = {tool["name"] for tool in remote["tools"]}
    assert "upload_file" not in names and "update_cell" in names
    await http.delete(url, headers=headers)


async def import_history(root):
    channel = {"channel": "signal", "chat_id": "trial"}
    batch = {
        "conversation": dict(
            channel,
            title="Example",
            kind="direct",
            participants=[{"id": "a", "name": "A"}],
            last_message_ms=1700000000000,
        ),
        "messages": [
            dict(
                channel,
                msg_id="m1",
                sender_id="a",
                sender_name="A",
                from_me=False,
                sent_ms=1700000000000,
                text="Synthetic moonflower",
            )
        ],
    }
    result = await local(
        root / "mcp-comms_signal-admin.sock",
        "tools/call",
        {"name": "import_history", "arguments": batch},
    )
    assert result["structuredContent"]["inserted"] == 1


async def trial(root, binaries):
    token = secrets.token_urlsafe()
    for name in ("botpartyd", "commsd", "comms_signald", "gdrived"):
        shutil.copy(binaries / name, root)
    selected = [root / "botpartyd", root / "commsd", root / "gdrived"]
    routes = endpoints(selected, root)
    assert set(routes) == {
        "/mcp/botparty",
        "/mcp/comms",
        "/mcp/gdrive",
    }
    async with (
        TestServer(application(routes, token)) as server,
        httpx.AsyncClient(headers={"Authorization": "Bearer " + token}, trust_env=False) as http,
    ):
        for iteration in range(2):
            if iteration:
                for binary in selected:
                    replacement = root / "replacement"
                    shutil.copy(binaries / binary.name, replacement)
                    replacement.replace(binary)
            async with AsyncExitStack() as stack:
                for binary in selected:
                    await stack.enter_async_context(daemon(binary, root))
                if not iteration:
                    result = await local(
                        root / "mcp-gdrive-admin.sock",
                        "tools/call",
                        {"name": "offer_tools", "arguments": {"uploading": "hidden"}},
                    )
                    assert not result["isError"]
                await check_discovery(root, server, http)
                if not iteration:
                    await stack.enter_async_context(daemon(root / "comms_signald", root))
                    await import_history(root)
                async with client(str(server.make_url("/mcp/botparty")), http) as (room, _):
                    joined = await room.call_tool("join", {"harness": "codex", "name": "Synthetic"})
                    seat = int(joined.content[0].text.split()[1].rstrip(":"))
                    roster = await room.call_tool("roster", {"me": seat})
                    assert "Synthetic" in roster.content[0].text
                async with client(str(server.make_url("/mcp/comms")), http) as (chat, _):
                    found = await chat.call_tool("search", {"query": "moonflower"})
                    assert len(found.structuredContent["hits"]) == 1
                for path in (
                    "/mcp/comms/ingest",
                    "/settings/comms",
                    "/mcp/comms_signal",
                    "/mcp/botparty/delivery",
                ):
                    assert (
                        await http.post(str(server.make_url(path)), json=initialize())
                    ).status_code == 404
        print(
            "Drive discovery, Botparty, Signal import, Comms search, restart and private routes passed."
        )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(trial(Path(tmp), Path(sys.argv[1]).resolve()))
