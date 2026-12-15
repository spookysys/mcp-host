"""Use synthetic Botparty and Signal data with the installed suite binaries."""

import asyncio
import json
import secrets
import shutil
import sys
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path

import httpx
from aiohttp.test_utils import TestServer

from expose import application, endpoints
from private_trial import INIT
from trial import client, daemon


async def local(path, method, params):
    reader, writer = await asyncio.open_unix_connection(path)
    try:
        for msg in (INIT, {"jsonrpc": "2.0", "id": 2, "method": method, "params": params}):
            writer.write(json.dumps(msg).encode() + b"\n")
            await writer.drain()
            reply = json.loads(await reader.readline())
        return reply["result"]
    finally:
        writer.close()
        await writer.wait_closed()


async def consent(root, server, http):
    admin = root / "mcp-gdrive-admin.sock"
    url = str(server.make_url("/mcp/gdrive"))
    init = dict(
        INIT, params=dict(INIT["params"], clientInfo={"name": "claude-code", "version": "1"})
    )
    headers = {"Mcp-Session-Id": (await http.post(url, json=init)).headers["Mcp-Session-Id"]}
    await http.post(url, headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    args = {"spreadsheet_id": "synthetic", "cell": "Example!A1", "value": "Trial"}
    call = {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "update_cell", "arguments": args},
    }
    async with asyncio.TaskGroup() as group:
        pending = group.create_task(http.post(url, headers=headers, json=call))
        for _ in range(60):
            result = await local(admin, "resources/read", {"uri": "mcp://status"})
            requests = json.loads(result["contents"][0]["text"]).get("pending_approvals", [])
            if requests:
                break
            assert not pending.done(), "The daemon did not wait for approval"
            await asyncio.sleep(0.05)
        assert len(requests) == 1 and "Example!A1" in requests[0]["summary"]
        decision = {"id": requests[0]["id"], "decision": "reject", "note": "Trial refusal"}
        await local(admin, "tools/call", {"name": "decide_approval", "arguments": decision})
    reply = pending.result().json()["result"]
    assert reply["isError"] and "Trial refusal" in reply["content"][0]["text"]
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
        root / "mcp-chat_signal-admin.sock",
        "tools/call",
        {"name": "import_history", "arguments": batch},
    )
    assert result["structuredContent"]["inserted"] == 1


async def trial(root, binaries):
    token = secrets.token_urlsafe()
    for name in ("botpartyd", "chatd", "chat_signald", "gdrived"):
        shutil.copy(binaries / name, root)
    selected = [root / "botpartyd", root / "chatd", root / "gdrived"]
    routes = endpoints(selected, root)
    assert {k for k in routes if k.startswith("/mcp/")} == {
        "/mcp/botparty",
        "/mcp/chat",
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
                async with client(str(server.make_url("/mcp/gdrive")), http) as (drive, _):
                    names = {tool.name for tool in (await drive.list_tools()).tools}
                    assert "upload_file" not in names and "update_cell" in names
                await consent(root, server, http)
                if not iteration:
                    await stack.enter_async_context(daemon(root / "chat_signald", root))
                    await import_history(root)
                async with client(str(server.make_url("/mcp/botparty")), http) as (room, _):
                    joined = await room.call_tool("join", {"harness": "codex", "name": "Synthetic"})
                    seat = int(joined.content[0].text.split()[1].rstrip(":"))
                    roster = await room.call_tool("roster", {"me": seat})
                    assert "Synthetic" in roster.content[0].text
                async with client(str(server.make_url("/mcp/chat")), http) as (chat, _):
                    found = await chat.call_tool("search", {"query": "moonflower"})
                    assert len(found.structuredContent["hits"]) == 1
                for path in (
                    "/mcp/chat/ingest",
                    "/settings/chat",
                    "/mcp/chat_signal",
                    "/mcp/botparty/delivery",
                ):
                    assert (
                        await http.post(str(server.make_url(path)), json=INIT)
                    ).status_code == 404
        print(
            "Enforced refusal, Botparty, Signal import, Chat search, restart and private routes passed."
        )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(trial(Path(tmp), Path(sys.argv[1]).resolve()))
