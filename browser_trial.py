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
from host import drafts
from private_trial import certificate, free_port, serve_site, trial_site
from trial import client


async def stop(process):
    if process.returncode is None:
        process.kill()
    await process.wait()


@asynccontextmanager
async def isolated_accounts(binary, root, issuer, suite):
    process = await asyncio.create_subprocess_exec(
        "unshare",
        "--user",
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


async def greet(chrome, subject, url, callback, cert):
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
        reply = await session.call_tool("greet", {"name": "Ada"})
    await page.close()
    return reply.content[0].text


async def check_subscriptions(chrome, page, chat):
    # All windows use the disposable daemons started by isolated_accounts.
    other = await chrome.new_page(ignore_https_errors=True)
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
    await other.get_by_text("Sign out", exact=True).click()
    await other.close()


async def search_chat(page, count):
    await page.get_by_text("1 conversation" if count else "0 conversations", exact=True).wait_for()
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
        provider = await launch("node", "provider.mjs", issuer, origin, cert, key)
        assert await provider.stdout.readline() == b"ready\n"
        assignments = await stack.enter_async_context(
            isolated_accounts(binary, root, issuer, suite)
        )
        users = root / "users.json"
        users.write_text(json.dumps(assignments))
        config = trial_site(suite)
        config["services"]["hello"]["publish"] = True
        (listing,) = drafts(config)
        # Keep the published paths and substitute the private HTTPS origin.
        card = urlsplit(listing["websiteUrl"]).fragment
        remote = urlsplit(listing["remotes"][0]["url"]).path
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
        config["services"]["hello"]["publish"] = False
        assert "/mcp/hello" not in (await http.get(origin)).text
        config["services"]["hello"]["publish"] = True
        await page.goto(origin + "/#" + card)
        article = page.locator("article:target")
        assert await article.locator("h2").inner_text() == listing["title"]
        listed = await article.locator("code").inner_text()
        assert listed == origin + remote
        await page.screenshot(path=tools / "home.png")
        await page.get_by_role("link", name="Configure Hello").click()
        await authorize(page, "one")
        await page.wait_for_url(origin + "/settings/hello/index.html")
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
            await check_subscriptions(chrome, page, chat)
            await chat.close()
            await page.get_by_role("tab", name="Drive").click()
            await page.get_by_role("link", name="the Google Cloud console").wait_for()
            await page.screenshot(path=tools / "drive.png")
            for path in ("botparty/main", "chat/ingest"):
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
            await page.goto(origin + "/settings/chat")
            await search_chat(page, 1)
            await page.screenshot(path=tools / "search.png", full_page=True)
            await page.goto(origin + "/settings/hello")
            await page.locator("summary").first.wait_for()

        for subject, expected in (("one", "Welcome, Ada!"), ("two", "Hello, Ada!")):
            assert (
                await greet(chrome, subject, listed, origin + "/agent-callback", cert) == expected
            )
        # Expire the site session while the page is open. The provider grant is still valid.
        access.settings.sessions.clear()
        await page.reload()
        await page.wait_for_url(origin + "/settings/hello/index.html")
        await page.locator("summary").first.wait_for()
        assert access.settings.sessions
        await page.get_by_text("Sign out", exact=True).click()
        await page.wait_for_url(origin + "/")
        assert not access.settings.sessions
        print("Browser sign-in, consent, settings, agent greeting and sign-out passed.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(
            trial(Path(tmp), Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3:])
        )
