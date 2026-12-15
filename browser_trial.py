"""Run a private browser trial with a local OAuth provider and Caddy."""

import asyncio
import json
import os
import secrets
import shutil
import ssl
import sys
import tempfile
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import OAuthClientInformationFull
from playwright.async_api import async_playwright

from access import Access
from host import drafts, endpoint
from private_trial import certificate, free_port, serve_site, trial_site
from trial import check_private_tool, client, initialize


async def stop(process):
    if process.returncode is None:
        process.kill()
    await process.wait()


@asynccontextmanager
async def isolated_accounts(binary, root, issuer, suite):
    process = await asyncio.create_subprocess_exec(
        "unshare",
        "--user",
        "--net",
        "--map-auto",
        "--map-root-user",
        sys.executable,
        "-B",
        Path(__file__).with_name("private_trial.py"),
        binary,
        "--workers",
        *suite,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        location = await process.stdout.readline()
        if not location:
            raise RuntimeError("The isolated workers did not start")
        folder = Path(location.decode().strip())
        users = []
        for subject, account in (("one", "1001"), ("two", "1002")):
            directory = folder / account
            uid = directory.stat().st_uid
            (root / str(uid)).symlink_to(directory)
            users.append({"issuer": issuer, "subject": subject, "uid": uid})
        yield users
    finally:
        process.stdin.close()
        if await process.wait():
            raise RuntimeError("Worker process failed")


async def authorize(page, subject):
    await page.locator("[name=login]").fill(subject)
    await page.locator("[name=password]").fill(secrets.token_urlsafe())
    await page.locator("button[type=submit]").click()
    await page.get_by_text("Continue", exact=True).click()


class Assistant:
    """One fresh profile for a registered public client."""

    def __init__(self, callback):
        self.info = OAuthClientInformationFull(
            client_id="assistant",
            token_endpoint_auth_method="none",
            redirect_uris=[callback],
            scope="mcp",
        )
        self.tokens = None

    async def get_tokens(self):
        return self.tokens

    async def set_tokens(self, tokens):
        self.tokens = tokens

    async def get_client_info(self):
        return self.info

    async def set_client_info(self, info):
        raise AssertionError("Unexpected client registration")


@asynccontextmanager
async def assistant(chrome, subject, url, cert, others):
    callback = urljoin(url, "/agent-callback")
    page = await chrome.new_page(ignore_https_errors=True)
    profile = Assistant(callback)

    async def login(address):
        await page.goto(address)
        await authorize(page, subject)

    async def result():
        await page.wait_for_url(callback + "?*")
        query = parse_qs(urlsplit(page.url).query)
        return query["code"][0], query["state"][0]

    auth = OAuthClientProvider(url, profile.info, profile, login, result)
    async with (
        httpx.AsyncClient(
            auth=auth,
            verify=ssl.create_default_context(cafile=str(cert)),
            trust_env=False,
            timeout=30,
        ) as http,
        client(url, http) as (session, _),
    ):
        for other in others:
            # Disable automatic sign-in so the SDK cannot obtain a second grant.
            headers = {"Authorization": "Bearer " + profile.tokens.access_token}
            denied = await http.post(other, json=initialize(), headers=headers, auth=None)
            assert denied.status_code == 401
        yield session
    await page.close()


async def check_subscriptions(page, chat, other):
    # All windows use the disposable daemons started by isolated_accounts.
    await other.goto(chat.url)
    await authorize(other, "two")
    await other.get_by_text("No messages yet.").wait_for()

    async with page.expect_popup() as popup:
        await page.get_by_role("link", name="Open in new tab").click()
    mirror = await popup.value
    await mirror.get_by_text("0 agents connected").wait_for()

    async def send(message):
        await chat.get_by_label("Message as Human").fill(message)
        await chat.get_by_role("button", name="Send to room").click()
        await chat.get_by_text(message).wait_for()

    await send("First update")
    await mirror.get_by_text("First update").wait_for()
    await mirror.close()
    await send("After close")
    await other.reload()
    await other.get_by_text("No messages yet.").wait_for()
    await other.goto(urljoin(chat.url, "/settings/chat"))
    await search_chat(other, 0)


async def check_approvals(chrome, page, other, origin, cert, tools):
    url = endpoint(origin, "gdrive")
    await other.goto(origin + "/settings/gdrive")
    await other.get_by_role("tab", name="Drive", selected=True).wait_for()

    def update(session, cell):
        args = {"spreadsheet_id": "synthetic", "cell": cell, "value": "Trial"}
        return session.call_tool("update_cell", args)

    def reached_drive(reply):
        # The isolated daemon has no Google credentials or external network.
        assert reply.isError and "no OAuth client" in reply.content[0].text, reply

    async def reject(window, request, target, note, screenshot=None):
        card = window.locator(".approval")
        await card.get_by_text(target, exact=False).wait_for()
        assert await card.count() == 1 and not request.done()
        await card.locator("input").fill(note)
        if screenshot:
            summary = await card.locator(".asked").inner_text()
            assert all(field in summary for field in (target, "synthetic", "Trial")), summary
            await card.screenshot(path=screenshot)
        await card.get_by_role("button", name="Reject").click()
        reply = await request
        assert reply.isError and note in reply.content[0].text
        await card.wait_for(state="detached")

    accounts = (("one", page, "Example!A1"), ("two", other, "Example!B2"))
    async with AsyncExitStack() as stack:
        sessions = {}
        for subject, _, _ in accounts:
            session = await stack.enter_async_context(assistant(chrome, subject, url, cert, ()))
            names = {tool.name for tool in (await session.list_tools()).tools}
            assert "update_cell" in names and "decide_approval" not in names
            await check_private_tool(session, "decide_approval", {"id": 1, "decision": "reject"})
            sessions[subject] = session
        async with asyncio.TaskGroup() as group:
            pending = {}
            for subject, _, cell in accounts:
                pending[subject] = group.create_task(update(sessions[subject], cell))
            for _, window, cell in accounts:
                await window.locator(".approval").get_by_text(cell, exact=False).wait_for()
            for subject, window, cell in accounts:
                await reject(
                    window, pending[subject], cell, "Declined by " + subject,
                    tools / f"approval-{subject}.png",
                )

            # A single approval must leave the next request waiting.
            for cell, decision in (("Example!C3", "Approve once"), ("Example!D4", "Allow 15 min")):
                request = group.create_task(update(sessions["one"], cell))
                card = page.locator(".approval")
                await card.get_by_text(cell, exact=False).wait_for()
                assert not request.done()
                await card.get_by_role("button", name=decision).click()
                reached_drive(await request)
                await card.wait_for(state="detached")

            # The temporary grant follows the account across assistant connections.
            async with assistant(chrome, "one", url, cert, ()) as fresh:
                reached_drive(await update(fresh, "Example!E5"))
            # Neither a different account nor a different permission group inherits it.
            restore = group.create_task(
                sessions["one"].call_tool("restore_file", {"file_id": "synthetic-file"})
            )
            write = group.create_task(update(sessions["two"], "Example!F6"))
            await reject(page, restore, "synthetic-file", "Different group")
            await reject(other, write, "Example!F6", "Different account")


async def search_chat(page, count):
    await page.get_by_text("1 conversation" if count else "0 conversations", exact=True).wait_for()
    assert await page.get_by_role("tab").count() == 0
    assert not await page.evaluate('mcpPageHost.available("chat", "admin")')
    body = await page.locator("body").inner_text()
    assert not any(term in body for term in ("Developer info", "Import & cleanup", "systemctl"))
    await page.get_by_role("searchbox").fill("moonflower")
    await page.get_by_role("button", name="Search", exact=True).click()
    await page.get_by_text("1 result" if count else "0 results", exact=True).wait_for()
    if count:
        await page.get_by_text("Synthetic moonflower").first.click()
        await page.locator(".comms-pane").last.get_by_text("Synthetic moonflower").wait_for()


async def trial(root, binary, tools, suite):
    async with AsyncExitStack() as stack:

        async def launch(*args):
            process = await asyncio.create_subprocess_exec(
                *args,
                cwd=root,
                env={
                    "PATH": os.defpath,
                    "MCP_CLIENT_SECRET": os.environ["MCP_CLIENT_SECRET"],
                    "HOME": str(root),
                    "XDG_DATA_HOME": str(root / "data"),
                    "XDG_CONFIG_HOME": str(root / "config"),
                },
                stdout=asyncio.subprocess.PIPE,
            )
            stack.push_async_callback(stop, process)
            return process

        origin = f"https://127.0.0.1:{free_port()}"
        issuer = f"https://127.0.0.1:{free_port()}"
        cert, key = certificate(root)
        shutil.copy(Path(__file__).with_name("provider.mjs"), root)
        (root / "node_modules").symlink_to(tools / "node_modules")
        config = trial_site(suite)
        services = config["services"]
        resources = [endpoint(origin, name) for name in services]
        provider = await launch("node", "provider.mjs", issuer, origin, cert, key, *resources)
        assert await provider.stdout.readline() == b"ready\n"
        assignments = await stack.enter_async_context(
            isolated_accounts(binary, root, issuer, suite)
        )
        users = root / "users.json"
        users.write_text(json.dumps(assignments))
        services["hello"]["publish"] = True
        if suite:
            services["chat"].update(
                publish=True,
                name="org.example/chat",
                version="1.0.0",
                description="Search your messages.",
                first_use="Ask your assistant to search your messages for moonflower.",
            )
        listings = drafts(config)
        config.update(
            origin=origin,
            issuer=issuer,
            client_id="trial",
            assets=str(tools / "cockpit"),
            authorization=issuer + "/auth",
            token=issuer + "/token",
            introspection=issuer + "/token/introspection",
        )
        access = Access(config, users, root)
        http = await serve_site(stack, root, tools / "caddy", access)
        pw = await stack.enter_async_context(async_playwright())
        chrome = await pw.chromium.launch(
            executable_path=shutil.which("google-chrome"), headless=True, chromium_sandbox=True
        )
        stack.push_async_callback(chrome.close)
        page = await chrome.new_page(
            ignore_https_errors=True, viewport={"width": 960, "height": 720}
        )
        page.on("pageerror", lambda e: print("Page error", str(e)[:120]))
        listed = {}
        # Keep the draft paths and substitute the private HTTPS origin.
        for listing in listings:
            card = urlsplit(listing["websiteUrl"]).fragment
            remote = urlsplit(listing["remotes"][0]["url"]).path
            await page.goto(origin + "/#" + card)
            article = page.locator("article:target")
            assert await article.locator("h2").inner_text() == listing["title"]
            address = await article.locator("code").inner_text()
            assert address == origin + remote
            listed[listing["title"]] = address
        assert set(listed) == ({"Hello", "Chat"} if suite else {"Hello"})
        assert await page.locator("article").count() == len(listings)
        if suite:
            assert "/mcp/botparty" not in (await http.get(origin)).text
        await page.screenshot(path=tools / "home.png", full_page=True)
        destination = page.url
        await page.goto("about:blank")
        await page.set_viewport_size({"width": 360, "height": 720})
        await page.goto(destination)
        article = page.locator("article:target")
        await article.locator("code").wait_for()
        assert await article.evaluate("el => el.getBoundingClientRect().bottom <= innerHeight")
        assert await article.evaluate("el => getComputedStyle(el).outlineStyle == 'solid'")
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        await page.screenshot(path=tools / "mobile.png")
        await page.set_viewport_size({"width": 960, "height": 720})
        await page.get_by_role("link", name="Configure Hello").click()
        await page.get_by_role("link", name="Cancel").click()
        await page.get_by_text("Sign-in did not finish").wait_for()
        assert not access.settings.sessions and not access.settings.flows
        await page.screenshot(path=tools / "retry.png")
        await page.get_by_role("link", name="Try again").click()
        await authorize(page, "one")
        await page.wait_for_url(origin + "/settings/hello/index.html")
        await page.locator("summary").first.wait_for()
        # Simulate a partial release without modifying the supplied build.
        pages = access.settings.pages
        installed = pages["hello"]
        pages["hello"] = root / "incomplete"
        pages["hello"].mkdir()
        shutil.copy(installed / "style.css", pages["hello"])
        assert (await page.reload()).status == 503
        await page.get_by_text("Settings are unavailable").wait_for()
        await page.get_by_role("button", name="Sign out").wait_for()
        assert str(root) not in await page.locator("body").inner_text()
        await page.screenshot(path=tools / "unavailable.png")
        pages["hello"] = installed
        await page.reload()
        await page.locator("summary").first.wait_for()
        await page.screenshot(path=tools / "settings.png")
        assert "main, admin" not in await page.locator("body").inner_text()
        await page.locator("summary").first.click()
        await page.locator("input").first.fill("Welcome")
        await page.locator("main button").last.click()
        await page.get_by_text("the greeting is now", exact=False).wait_for()
        await page.screenshot(path=tools / "configured.png")

        if suite:
            await page.goto(origin)
            await page.get_by_role("link", name="Configure Botparty").click()
            await page.get_by_role("tab", name="Botparty", selected=True).wait_for()
            assert await page.get_by_role("tab").count() == 3
            await page.get_by_role("tabpanel").locator("button").first.wait_for()
            await page.screenshot(path=tools / "botparty.png")
            async with page.expect_popup() as popup:
                await page.get_by_role("button", name="Open chat window").click()
            chat = await popup.value
            await chat.get_by_text("0 agents connected").wait_for()
            await chat.reload()
            await chat.get_by_text("0 agents connected").wait_for()
            assert (
                await chat.locator(".chat-body").evaluate("el => getComputedStyle(el).display")
                == "grid"
            )
            await chat.screenshot(path=tools / "chat.png", full_page=True)
            other = await chrome.new_page(ignore_https_errors=True)
            await check_subscriptions(page, chat, other)
            await chat.close()
            await page.get_by_role("tab", name="Drive").click()
            await page.get_by_role("link", name="the Google Cloud console").wait_for()
            await page.screenshot(path=tools / "drive.png")
            await check_approvals(chrome, page, other, origin, cert, tools)
            await other.get_by_text("Sign out", exact=True).click()
            await other.close()
            for path in ("botparty/main", "chat/ingest", "chat"):
                assert (
                    await page.evaluate("path => fetch('/wire/' + path).then(r => r.status)", path)
                    == 404
                )
            await page.get_by_role("tab", name="History").click()
            last = page.get_by_text("Last read ").first
            previous = await last.inner_text()
            await page.get_by_role("button", name="Read what is new").click()
            await last.filter(has_not_text=previous).wait_for()
            await page.screenshot(path=tools / "history.png", full_page=True)
            async def interrupt(socket):
                if offline:
                    async def disconnect(_):
                        await socket.close()

                    socket.on_message(disconnect)
                else:
                    socket.connect_to_server()

            offline = True
            await page.route_web_socket("**/wire/chat/main", interrupt)
            await page.goto(origin + "/settings/chat/index.html#signal")
            await page.get_by_text("Chat is unavailable").wait_for()
            assert "systemctl" not in await page.locator("body").inner_text()
            await page.screenshot(path=tools / "chat-retry.png")
            offline = False
            await page.get_by_role("button", name="Reload", exact=True).click()
            await search_chat(page, 1)
            await page.screenshot(path=tools / "search.png", full_page=True)
            await page.goto(origin + "/settings/hello")
            await page.locator("summary").first.wait_for()

        for subject, expected in (("one", "Welcome, Ada!"), ("two", "Hello, Ada!")):
            for title, url in listed.items():
                others = set(resources) - {url}
                async with assistant(chrome, subject, url, cert, others) as session:
                    if title == "Hello":
                        reply = await session.call_tool("greet", {"name": "Ada"})
                        assert reply.content[0].text == expected
                    else:
                        reply = await session.call_tool("search", {"query": "moonflower"})
                        hits = reply.structuredContent["hits"]
                        assert [hit["text"] for hit in hits] == (
                            ["Synthetic moonflower"] if subject == "one" else []
                        )
        # Expire the site session while the page is open. The provider grant is still valid.
        access.settings.sessions.clear()
        await page.reload()
        await page.wait_for_url(origin + "/settings/hello/index.html")
        await page.locator("summary").first.wait_for()
        assert access.settings.sessions
        # A failed access check must leave a way to sign out without exposing any services.
        for path in ("/settings/hello/index.html", "/"):
            users.unlink()
            assert (await page.goto(origin + path)).status == 503
            body = await page.locator("body").inner_text()
            assert "We cannot check your access" in body, body
            assert "Hello" not in body and "Botparty" not in body and str(root) not in body
            if path != "/":
                users.write_text(json.dumps(assignments))
                await page.reload()
                await page.locator("summary").first.wait_for()
        await page.screenshot(path=tools / "access-unavailable.png")
        await page.get_by_text("Sign out", exact=True).click()
        await page.wait_for_url(origin + "/")
        assert not access.settings.sessions
        print("Browser sign-in, recovery, consent, settings, assistant calls and sign-out passed.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(
            trial(Path(tmp), Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3:])
        )
