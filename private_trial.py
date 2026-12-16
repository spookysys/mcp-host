"""Private HTTPS trial. Run in a disposable Linux user namespace."""

import asyncio
import json
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

import httpx
from aiohttp import ClientSession, WSMsgType, web
from aiohttp.test_utils import TestServer, make_mocked_request

from access import Access
from host import drafts
from suite_trial import import_history
from transport import GatewayConnector
from trial import initialize, local

HERE = Path(__file__).resolve().parent


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def wait_for(path, process):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.returncode is not None:
            raise RuntimeError(f"{path.name} startup exited with {process.returncode}")
        if path.is_socket():
            return
        await asyncio.sleep(0.02)
    raise TimeoutError(path.name)


@asynccontextmanager
async def run(root, *command, uid=None, umask=-1):
    home = root / str(uid) / "private" if uid else root
    env = {"PATH": str(root) + ":" + os.defpath, "HOME": str(home), "XDG_RUNTIME_DIR": str(home)}
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=root,
        env=env,
        umask=umask,
        **({"user": uid, "group": uid, "extra_groups": []} if uid else {}),
        stdout=subprocess.DEVNULL,
    )
    try:
        yield process
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()


def certificate(root):
    cert = root / "cert.pem"
    key = root / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-addext",
            "basicConstraints=critical,CA:FALSE",
            "-keyout",
            key,
            "-out",
            cert,
        ],
        check=True,
        timeout=10,
        stderr=subprocess.DEVNULL,
    )
    os.environ["SSL_CERT_FILE"] = str(cert)
    os.environ["MCP_CLIENT_SECRET"] = secrets.token_urlsafe(48)
    return cert, key


async def serve(stack, app, path):
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    stack.push_async_callback(runner.cleanup)
    await web.UnixSite(runner, str(path)).start()


async def serve_site(stack, root, caddy, access):
    cert, key = root / "cert.pem", root / "key.pem"
    origin = access.origin
    listener = root / "access.sock"
    await serve(stack, access.application(), listener)
    conf = root / "Caddyfile"
    conf.write_text(f"""{{
    admin off
    auto_https off
}}
{origin} {{
    bind 127.0.0.1
    tls {cert} {key}
    reverse_proxy unix/{listener}
}}
""")
    proxy = await stack.enter_async_context(run(root, caddy, "run", "--config", conf))
    http = await stack.enter_async_context(
        httpx.AsyncClient(
            verify=ssl.create_default_context(cafile=str(cert)), trust_env=False, timeout=5
        )
    )
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if proxy.returncode is not None:
            raise RuntimeError(f"Caddy exited with {proxy.returncode} during startup")
        try:
            meta = await http.get(origin + "/.well-known/oauth-protected-resource/mcp/hello")
            assert meta.json()["resource"] == origin + "/mcp/hello"
            return http
        except httpx.ConnectError:
            await asyncio.sleep(0.1)
    raise TimeoutError("Caddy is running but did not serve the Hello metadata")


def trial_site(suite):
    site = json.loads((HERE / "site.example.json").read_text())
    if suite:
        for name, title in (
            ("gdrive", "Drive"),
            ("botparty", "Botparty"),
            ("history", "History"),
            ("comms", "Comms"),
        ):
            site["services"][name] = {
                "title": title,
                "description": "Private trial",
                "first_use": "Review your settings.",
                "settings": True if name == "comms" else "essentials",
                "settings_main": "only" if name == "comms" else name == "history",
                "publish": False,
            }
    return site


async def accounts(stack, root, binary, suite=None):
    root.chmod(0o755)
    os.umask(0o077)
    for file in ("host.py", "expose.py", "transport.py"):
        shutil.copy(HERE / file, root)
        (root / file).chmod(0o644)
    site = trial_site(suite)
    (root / "secret-tool").symlink_to("/usr/bin/false")
    for name in site["services"]:
        target = root / (name + "d")
        shutil.copy(binary if name == "hello" else suite / target.name, target)
        target.chmod(0o755)
    (root / "site.json").write_text(json.dumps(site))
    (root / "site.json").chmod(0o644)
    gateways = {}
    daemons = {}
    for uid in (1001, 1002):
        folder = root / str(uid)
        folder.mkdir()
        os.chown(folder, uid, 0)
        folder.chmod(0o2710)
        home = folder / "private"
        home.mkdir(mode=0o700)
        (home / "data").write_text(str(uid))
        for path in (home, home / "data"):
            os.chown(path, uid, uid)
        for name in site["services"]:
            process = await stack.enter_async_context(run(root, root / (name + "d"), uid=uid))
            await wait_for(home / f"mcp-{name}-admin.sock", process)
            if name == "hello":
                daemons[uid] = process
        gateways[uid] = await start_gateway(stack, root, uid)

    return gateways, daemons


async def workers(root, binary, suite):
    # Chrome runs outside the namespace. Only the access service needs the gateway sockets.
    async with AsyncExitStack() as stack:
        await accounts(stack, root, binary, suite)
        if suite:
            async with ClientSession(connector=GatewayConnector(root, 1001)) as gateway:
                for path in ("/settings/comms", "/settings/comms/ingest"):
                    async with gateway.get("http://localhost" + path) as reply:
                        assert reply.status == 404
            signal = root / "comms_signald"
            shutil.copy(suite / signal.name, signal)
            signal.chmod(0o755)
            home = root / "1001/private"
            async with run(root, signal, uid=1001) as process:
                await wait_for(home / "mcp-comms_signal-admin.sock", process)
                await import_history(home)
        print(root, flush=True)
        await asyncio.to_thread(sys.stdin.read)


async def check_directory(config, users, root):
    hello = dict(config["services"]["hello"], settings=False, publish=True)
    hidden = dict(hello, title="Private service", publish=False)
    site = dict(config, origin="https://mcp.example.org", services={"hello": hello, "hidden": hidden})
    (listing,) = drafts(site)
    access = Access(site, users, root)
    async with TestServer(access.application()) as server, ClientSession() as http:
        async with http.get(server.make_url("/")) as reply:
            assert reply.status == 200
            body = await reply.text()
            assert f'id="{listing["websiteUrl"].split("#")[1]}"' in body
            assert listing["remotes"][0]["url"] in body
            assert "Private service" not in body and "/mcp/hidden" not in body
            assert "/login" not in body and "Configure" not in body
        for path, status in (("/site.css", 200), ("/settings/hello", 404), ("/login", 404)):
            async with http.get(server.make_url(path), allow_redirects=False) as reply:
                assert reply.status == status


async def setup(stack, root, binary, caddy):
    gateways, daemons = await accounts(stack, root, binary)
    users = root / "users.json"
    shutil.copy(HERE / "users.example.json", users)
    cert, key = certificate(root)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    port = free_port()
    origin = f"https://127.0.0.1:{port}"
    resource = origin + "/mcp/hello"
    claims = {}
    issuer = "https://login.example.org"

    async def introspect(request):
        token = (await request.post())["token"]
        if token == "outage" and token not in claims:
            raise web.HTTPServiceUnavailable()
        answer = web.json_response(claims.get(token, {"active": False}))
        if token in ("withdraw", "outage"):
            claims.pop(token, None)
        return answer

    async def exchange(request):
        if (await request.post())["code"] == "cancel":
            logout = await http.post(origin + "/logout", headers={"Origin": origin})
            assert logout.status_code == 303
        return web.json_response({"access_token": "page"})

    provider = web.Application()
    provider.router.add_post("/token", exchange)
    provider.router.add_post("/introspect", introspect)
    server = TestServer(provider)
    await server.start_server(ssl=tls)
    stack.push_async_callback(server.close)
    config = {
        "origin": origin,
        "issuer": issuer,
        "client_id": "trial",
        "services": json.loads((HERE / "site.example.json").read_text())["services"],
        "introspection": f"https://127.0.0.1:{server.port}/introspect",
    }
    await check_directory(config, users, root)
    config.update(
        assets=str(root),
        authorization=issuer + "/auth",
        token=f"https://127.0.0.1:{server.port}/token",
    )
    access = Access(config, users, root)
    if caddy is None:
        runner = web.AppRunner(access.application(), access_log=None)
        await runner.setup()
        stack.push_async_callback(runner.cleanup)
        await web.TCPSite(runner, "127.0.0.1", port, ssl_context=tls).start()
        http = await stack.enter_async_context(
            httpx.AsyncClient(verify=ssl.create_default_context(cafile=str(cert)), trust_env=False)
        )
    else:
        http = await serve_site(stack, root, caddy, access)
    return http, resource, claims, gateways, daemons, access


async def start_gateway(stack, root, uid):
    path = root / str(uid) / "gateway.sock"
    path.unlink(missing_ok=True)
    proc = await stack.enter_async_context(
        run(
            root,
            "/usr/bin/python3",
            "-B",
            "expose.py",
            "--socket",
            path,
            "--proxy-uid",
            "0",
            "--site",
            root / "site.json",
            "--bin-dir",
            root,
            uid=uid,
            umask=0o007,
        )
    )
    await wait_for(path, proc)
    socket_info = path.stat()
    assert (socket_info.st_uid, socket_info.st_gid, socket_info.st_mode & 0o777) == (uid, 0, 0o770)
    return proc


async def codex_greeting(root, url):
    if any(name != "lo" for _, name in socket.if_nameindex()):
        raise RuntimeError("Run the Codex trial with --net and loopback only")
    home = root / "client"
    home.mkdir()
    (home / "config.toml").write_text(f"""
[mcp_servers.hello]
url = "{url}"
bearer_token_env_var = "HELLO_TOKEN"
""")
    process = await asyncio.create_subprocess_exec(
        "codex",
        "app-server",
        cwd=home,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(home),
            "CODEX_HOME": str(home),
            "CODEX_CA_CERTIFICATE": str(root / "cert.pem"),
            "SSL_CERT_FILE": str(root / "cert.pem"),
            "HELLO_TOKEN": "one",
        },
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        limit=8 << 20,
    )

    async def call(number, method, **params):
        request = {"method": method, "params": params}
        if number:
            request["id"] = number
        process.stdin.write(json.dumps(request).encode() + b"\n")
        await process.stdin.drain()
        while number:
            line = await process.stdout.readline()
            if not line:
                raise RuntimeError("Codex stopped")
            reply = json.loads(line)
            if reply.get("id") == number:
                if "error" in reply:
                    raise RuntimeError(reply["error"])
                return reply["result"]

    try:
        await call(
            1,
            "initialize",
            clientInfo={"name": "trial", "version": "1"},
            capabilities={"experimentalApi": True},
        )
        await call(None, "initialized")
        thread = await call(2, "thread/start", ephemeral=True, cwd=str(home))
        result = await call(
            3,
            "mcpServer/tool/call",
            threadId=thread["thread"]["id"],
            server="hello",
            tool="greet",
            arguments={"name": "Ada"},
        )
        assert result["content"][0]["text"] == "one, Ada!", result
        print("Codex received one, Ada!")
    finally:
        process.stdin.close()
        if process.returncode is None:
            process.terminate()
        await process.wait()


async def trial(root, binary, caddy):
    async with AsyncExitStack() as stack:
        http, url, tokens, gateways, daemons, access = await setup(stack, root, binary, caddy)
        for sub in ("one", "two", "unknown", "expired", "wrong"):
            tokens[sub] = {
                "active": True,
                "iss": "https://login.example.org",
                "sub": sub,
                "exp": time.time() + 300,
                "aud": url,
                "scope": "mcp",
            }
        tokens["expired"].update(sub="one", exp=1)
        tokens["wrong"].update(sub="one", aud="other")

        async def post(user, msg=None, session=None, status=200):
            headers = {"Authorization": "Bearer " + user, "X-User-Id": "1002"} if user else {}
            if session:
                headers["Mcp-Session-Id"] = session
            response = await http.post(
                url, headers=headers, json=initialize() if msg is None else msg
            )
            assert response.status_code == status, (
                status,
                response.status_code,
                response.text[:100],
            )
            return response

        # Simulate the last bytes arriving after revocation, with real token introspection.
        pending = make_mocked_request(
            "POST",
            "/mcp/hello",
            headers={"Authorization": "Bearer one"},
            match_info={"service": "hello"},
        )

        async def finish_upload():
            tokens["one"]["active"] = False
            return json.dumps(initialize()).encode()

        pending.read = finish_upload
        try:
            await access.agent(pending)
        except web.HTTPUnauthorized:
            pass
        else:
            raise AssertionError("Forwarded a request after revocation")
        tokens["one"]["active"] = True

        print("Verifying access", flush=True)
        for user in ("", "unknown", "expired", "wrong", "invalid"):
            await post(user, status=401)
        call = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "greet", "arguments": {"name": "Ada"}},
        }

        async def set_greeting(home, word):
            result = await local(
                home / "mcp-hello-admin.sock",
                "tools/call",
                {"name": "set_greeting", "arguments": {"word": word}},
            )
            assert not result.get("isError"), result

        sessions = {}
        for uid, sub in ((1001, "one"), (1002, "two")):
            home = root / str(uid) / "private"
            await set_greeting(home, sub)
            sessions[sub] = (await post(sub)).headers["Mcp-Session-Id"]
            response = await post(sub, call, sessions[sub])
            assert response.json()["result"]["content"][0]["text"] == sub + ", Ada!"
            other = root / str(2003 - uid) / "private"
            code = """import socket, sys
for action in (lambda: open(sys.argv[1]), lambda: socket.socket(socket.AF_UNIX).connect(sys.argv[2])):
    try:
        action()
    except PermissionError:
        continue
    raise AssertionError('Cross-account access')
"""
            async with run(
                root,
                "/usr/bin/python3",
                "-c",
                code,
                other / "data",
                other / "mcp-hello.sock",
                uid=uid,
            ) as probe:
                assert await probe.wait() == 0
        if caddy is None:
            await codex_greeting(root, url)
        await post("two", call, sessions["one"], 404)
        # Verification can fail before or after a call. Only the latter may have made a change.
        for token, before in (("withdraw", 401), ("outage", 503)):
            tokens[token] = tokens["one"]
            withheld = await post(token, call, sessions["one"], 403)
            assert "Ada" not in withheld.text and "Mcp-Session-Id" not in withheld.headers
            assert "before trying again" in withheld.text
            await post(token, call, sessions["one"], before)
        await post("two", call, sessions["two"])
        # The browser trial checks login. Here we exercise a live settings connection across UIDs.
        tokens["page"] = dict(tokens["one"], aud=access.origin + "/settings", scope="settings")
        callback = access.origin + "/callback"
        missing = await http.get(callback, params={"state": "expired"})
        assert missing.status_code == 403 and "Try again" in missing.text
        login = await http.get(access.origin + "/settings/hello/index.html?view=1&mode=2")
        state = login.cookies["__Host-login"]
        wrong = await http.get(callback, params={"state": "wrong", "code": "success"})
        assert wrong.status_code == 403 and state in access.settings.flows
        denied = await http.get(callback, params={"state": state, "error": "access_denied"})
        assert 'href="/settings/hello/index.html?view=1&amp;mode=2"' in denied.text
        assert state not in access.settings.flows
        await http.get(callback, params={"state": state, "code": "success"})
        assert not access.settings.sessions
        for code in ("cancel", "success"):
            login = await http.get(access.origin + "/login")
            state = login.cookies["__Host-login"]
            reply = await http.get(callback, params={"state": state, "code": code})
            assert state not in access.settings.flows
            if code == "cancel":
                assert not access.settings.sessions and "__Host-settings" not in reply.cookies
        key = reply.cookies["__Host-settings"]
        await post("page", status=401)
        async with (
            ClientSession(cookies={"__Host-settings": key}) as browser,
            browser.ws_connect(
                access.origin + "/wire/hello",
                origin=access.origin,
                ssl=ssl.create_default_context(cafile=str(root / "cert.pem")),
            ) as wire,
        ):
            await wire.send_json(initialize())
            assert "result" in await wire.receive_json()
            await wire.send_json(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "set_greeting", "arguments": {"word": "Changed"}},
                }
            )
            assert "result" in await wire.receive_json()
            for sub, expected in (("one", "Changed"), ("two", "two")):
                result = await post(sub, call, sessions[sub])
                assert result.json()["result"]["content"][0]["text"] == expected + ", Ada!"
            tokens["page"]["active"] = False
            await wire.send_json(call)
            assert (await wire.receive(timeout=5)).type == WSMsgType.CLOSE
        users = root / "users.json"
        original = users.read_text()
        users.write_text(json.dumps(json.loads(original)[1:]))
        await post("one", call, sessions["one"], 401)
        await post("two", call, sessions["two"])
        users.write_text(original)
        await post("one", call, sessions["one"])
        tokens["one"]["active"] = False
        await post("one", call, sessions["one"], 401)
        await post("two", call, sessions["two"])
        gateways[1001].kill()
        await gateways[1001].wait()
        await start_gateway(stack, root, 1001)
        await post("one", status=401)
        tokens["one"]["active"] = True
        await post("one", call, sessions["one"], 404)
        fresh = (await post("one")).headers["Mcp-Session-Id"]
        assert (await post("one", call, fresh)).json()["result"]["content"][0][
            "text"
        ] == "Changed, Ada!"
        daemons[1001].kill()
        await daemons[1001].wait()
        await post("one", status=502)
        await post("two", call, sessions["two"])
        home = root / "1001" / "private"
        for door in ("mcp-hello.sock", "mcp-hello-admin.sock"):
            (home / door).unlink(missing_ok=True)
        restarted = await stack.enter_async_context(run(root, root / "hellod", uid=1001))
        await wait_for(home / "mcp-hello-admin.sock", restarted)
        new = (await post("one")).headers["Mcp-Session-Id"]
        assert (await post("one", call, new)).json()["result"]["content"][0][
            "text"
        ] == "Hello, Ada!"
        await set_greeting(home, "Restored")
        result = await post("one", call, new)
        assert result.json()["result"]["content"][0]["text"] == "Restored, Ada!"
        assert (home / "data").read_text() == "1001"
        assert (await post("two", call, sessions["two"])).json()["result"]["content"][0][
            "text"
        ] == "two, Ada!"
        print("HTTPS, two UIDs, private sockets and files, revocation and gateway restart passed.")


if __name__ == "__main__":
    if os.getuid() != 0 or Path("/proc/self/uid_map").read_text().split()[1] == "0":
        sys.exit("Run in a user namespace with --map-auto --map-root-user")
    with tempfile.TemporaryDirectory() as tmp:
        backend = Path(sys.argv[1]).resolve()
        if sys.argv[2] == "--workers":
            asyncio.run(
                workers(Path(tmp), backend, Path(sys.argv[3]) if len(sys.argv) > 3 else None)
            )
        else:
            caddy = None if sys.argv[2] == "--codex" else Path(sys.argv[2]).resolve()
            asyncio.run(trial(Path(tmp), backend, caddy))
