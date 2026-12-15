"""Run a private browser trial with a local OAuth provider and Caddy."""

import asyncio
import base64
import hashlib
import json
import os
import secrets
import shutil
import sys
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.async_api import async_playwright

from access import Access
from expose import application, endpoints
from private_trial import INIT, certificate, free_port, serve, serve_site
from trial import daemon


async def stop(process):
    if process.returncode is None:
        process.kill()
    await process.wait()


async def authorize(page, url):
    await page.goto(url)
    await page.locator("[name=login]").fill("one")
    await page.locator("[name=password]").fill(secrets.token_urlsafe())
    await page.locator("button[type=submit]").click()
    await page.get_by_text("Continue", exact=True).click()


async def trial(root, binary, tools):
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
        await stack.enter_async_context(daemon(binary, root))
        uid = os.getuid()
        folder = root / str(uid)
        folder.mkdir()
        await serve(
            stack, application(endpoints([binary], root), proxy_uid=uid), folder / "gateway.sock"
        )
        users = root / "users.json"
        users.write_text(json.dumps([{"issuer": issuer, "subject": "one", "uid": uid}]))
        config = json.loads(Path(__file__).with_name("site.example.json").read_text())
        config.update(
            origin=origin,
            issuer=issuer,
            client_id="trial",
            assets=str(tools / "cockpit"),
            authorization=issuer + "/auth",
            token=issuer + "/token",
            introspection=issuer + "/token/introspection",
        )
        config["services"]["hello"]["publish"] = True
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
        page.set_default_timeout(10000)
        page.on("pageerror", lambda e: print("Page error", str(e)[:120]))
        config["services"]["hello"]["publish"] = False
        assert "/mcp/hello" not in (await http.get(origin)).text
        config["services"]["hello"]["publish"] = True
        await page.goto(origin)
        assert await page.locator("code").inner_text() == origin + "/mcp/hello"
        await page.screenshot(path=tools / "home.png")
        await authorize(page, origin + "/settings/hello")
        await page.wait_for_url(origin + "/settings/hello")
        await page.locator("summary").first.wait_for()
        await page.screenshot(path=tools / "settings.png")
        assert "main, admin" not in await page.locator("body").inner_text()
        await page.locator("summary").first.click()
        await page.locator("input").first.fill("Welcome")
        await page.locator("main button").last.click()
        await page.get_by_text("the greeting is now", exact=False).wait_for()
        await page.screenshot(path=tools / "configured.png")

        agent = await chrome.new_page(ignore_https_errors=True)
        agent.set_default_timeout(10000)
        verifier = secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        data = {
            "client_id": "trial",
            "redirect_uri": origin + "/agent-callback",
            "resource": origin + "/mcp/hello",
        }
        query = urlencode(
            dict(
                data,
                response_type="code",
                scope="mcp",
                code_challenge=challenge,
                code_challenge_method="S256",
            )
        )
        await authorize(agent, issuer + "/auth?" + query)
        await agent.wait_for_url(origin + "/agent-callback?*")
        code = parse_qs(urlsplit(agent.url).query)["code"][0]
        response = await http.post(
            config["token"],
            auth=("trial", os.environ["MCP_CLIENT_SECRET"]),
            data=dict(data, code=code, code_verifier=verifier, grant_type="authorization_code"),
        )
        headers = {"Authorization": "Bearer " + response.json()["access_token"]}
        response = await http.post(data["resource"], json=INIT, headers=headers)
        headers["Mcp-Session-Id"] = response.headers["Mcp-Session-Id"]
        msg = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "greet", "arguments": {"name": "Ada"}},
        }
        response = await http.post(data["resource"], json=msg, headers=headers)
        assert response.json()["result"]["content"][0]["text"] == "Welcome, Ada!"
        # Expire the site session while the page is open. The provider grant is still valid.
        access.settings.sessions.clear()
        await page.reload()
        await page.wait_for_url(origin + "/settings/hello")
        await page.locator("summary").first.wait_for()
        assert access.settings.sessions
        await page.get_by_text("Sign out", exact=True).click()
        await page.wait_for_url(origin + "/")
        assert not access.settings.sessions
        print("Browser sign-in, consent, settings, agent greeting and sign-out passed.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(trial(Path(tmp), Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()))
