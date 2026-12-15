"""Browser sign-in and private access to application settings."""

import asyncio
import base64
import hashlib
import os
import secrets
import time
from html import escape
from pathlib import Path
from urllib.parse import urlencode

from aiohttp import ClientError, ClientSession, WSMsgType, web

from host import card_id, endpoint, settings_doors, settings_page
from transport import GatewayConnector, bridge

COOKIE = "__Host-settings"
FLOW = "__Host-login"
SIGN_OUT = '<form method="post" action="/logout"><button>Sign out</button></form>'


def cookie(reply, name, value, seconds):
    reply.set_cookie(name, value, max_age=seconds, secure=True, httponly=True, samesite="Lax")


def page_url(name, query=None):
    path = f"/settings/{name}/index.html"
    return path + "?" + urlencode(list(query.items())) if query else path


def page(body, assets="", *, status=200):
    return web.Response(
        status=status,
        content_type="text/html",
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "same-origin",
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        },
        text=f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>My services</title><link rel="stylesheet" href="/site.css">{assets}</head>
<body>{body}</body></html>""",
    )


class Settings:
    def __init__(self, access, config):
        self.access = access
        self.config = config
        self.resource = access.origin + "/settings"
        self.callback = access.origin + "/callback"
        self.pages = {
            name: Path(config["assets"]) / settings_page(name, info)
            for name, info in access.services.items()
            if info["settings"]
        }
        self.doors = {name: settings_doors(access.services[name]) for name in self.pages}
        self.sessions = {}
        self.flows = {}
        self.sign_in = "assets" in config
        if not self.sign_in:
            return
        for key in ("authorization", "token"):
            if not config[key].startswith("https://"):
                raise ValueError("Use HTTPS for sign-in")

    @staticmethod
    def check_page(folder=None):
        shell = Path(__file__).parent
        files = [shell / "site.css"]
        styles = []
        if folder is not None:
            styles.append(folder / "style.css")
            if (folder / "main.css").exists():
                styles.append(folder / "main.css")
            files.extend((shell / "wire.js", folder / "main.js", *styles))
        for path in files:
            if not path.is_file() or not os.access(path, os.R_OK) or not path.stat().st_size:
                raise OSError(f"Missing, unreadable or empty settings file: {path}")
        return styles

    def routes(self, app):
        app.router.add_get("/", self.view)
        app.router.add_get("/site.css", self.static)
        if not self.sign_in:
            return
        app.router.add_get("/login", self.login)
        app.router.add_get("/callback", self.finish)
        app.router.add_post("/logout", self.logout)
        app.router.add_get("/settings/{service}", self.redirect)
        app.router.add_get("/settings/{service}/index.html", self.view)
        app.router.add_get("/wire/{service}", self.wire)
        app.router.add_get("/wire/{service}/{door:main}", self.wire)
        app.router.add_get(r"/assets/{service}/{file:main\.js|style\.css|main\.css}", self.asset)
        app.router.add_get("/wire.js", self.static)

    async def static(self, request):
        return web.FileResponse(Path(__file__).with_name(request.path[1:]))

    def service(self, request):
        name = request.match_info["service"]
        if name not in self.pages:
            raise web.HTTPNotFound()
        return name

    async def asset(self, request):
        name = self.service(request)
        if not await self.account(request):
            raise web.HTTPForbidden()
        return web.FileResponse(
            self.pages[name] / request.match_info["file"],
            headers={"Cache-Control": "private, no-store"},
        )

    def home(self, signed_in):
        cards = []
        for name, info in self.access.services.items():
            if not (signed_in or info["publish"]):
                continue
            url = escape(endpoint(self.access.origin, name))
            link = (
                f'<a href="{page_url(name)}">Configure {escape(info["title"])}</a>'
                if name in self.pages
                else ""
            )
            cards.append(f"""<article id="{card_id(name)}"><h2>{escape(info["title"])}</h2>
<p>{escape(info["description"])}</p><p>Add this address to your assistant. Sign in and review the permissions it requests.</p>
<code>{url}</code><p>{escape(info["first_use"])}</p>
{link}</article>""")
        account = ""
        if self.sign_in:
            account = SIGN_OUT if signed_in else '<a href="/login">Sign in to see your services</a>'
        return page(
            '<main class="services"><h1>My services</h1>' + account + "".join(cards) + "</main>"
        )

    async def login(self, request):
        name = request.query.get("service")
        if name is not None and name not in self.pages:
            raise web.HTTPNotFound()
        destination = page_url(name) if name else "/"
        return self.start_login(request, destination)

    def start_login(self, request, destination):
        now = time.monotonic()
        self.flows = {k: v for k, v in self.flows.items() if v[0] > now}
        if len(self.flows) >= 1024:
            raise web.HTTPTooManyRequests()
        state = secrets.token_urlsafe()
        verifier = secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        self.flows.pop(request.cookies.get(FLOW), None)
        self.flows[state] = (now + 300, verifier, destination)
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.config["client_id"],
                "redirect_uri": self.callback,
                "resource": self.resource,
                "scope": "settings",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        reply = web.HTTPFound(self.config["authorization"] + "?" + query)
        cookie(reply, FLOW, state, 300)
        raise reply

    async def finish(self, request):
        state = request.cookies.get(FLOW)
        if not state or request.query.get("state") != state:
            return self.recover(status=403)
        flow = self.flows.get(state)
        if not flow:
            return self.recover()
        until, verifier, destination = flow
        if not verifier:
            return self.recover()
        if until <= time.monotonic() or "error" in request.query or not request.query.get("code"):
            self.flows.pop(state)
            return self.recover(destination)
        # Consume the verifier once. Sign-out can still cancel the pending exchange.
        self.flows[state] = (until, None, destination)
        data = {
            "grant_type": "authorization_code",
            "code": request.query["code"],
            "redirect_uri": self.callback,
            "resource": self.resource,
            "code_verifier": verifier,
        }
        try:
            async with self.access.http.post(
                self.config["token"], auth=self.access.auth, data=data, allow_redirects=False
            ) as response:
                if response.status != 200:
                    return self.recover(destination)
                token = (await response.json())["access_token"]
            uid = await self.access.identity(token, self.resource, "settings")
        except (ClientError, OSError, KeyError, TypeError, ValueError, web.HTTPServiceUnavailable):
            return self.recover(destination)
        finally:
            pending = self.flows.pop(state, None)
        now = time.monotonic()
        if not pending or until <= now or not uid:
            return self.recover(destination)
        self.sessions = {k: v for k, v in self.sessions.items() if v[0] > now}
        key = secrets.token_urlsafe()
        self.sessions.pop(request.cookies.get(COOKIE), None)
        self.sessions[key] = (now + 3600, token, uid)
        reply = web.HTTPFound(destination)
        cookie(reply, COOKIE, key, 3600)
        cookie(reply, FLOW, "", 0)
        raise reply

    def recover(self, destination="/", status=200):
        retry = "/login" if destination == "/" else escape(destination)
        return page(
            '<main class="services"><h1>Sign-in did not finish</h1>'
            "<p>Use the account that has access to this service.</p>"
            f'<p><a href="{retry}">Try again</a></p><a href="/">My services</a></main>',
            status=status,
        )

    async def account(self, request):
        key = request.cookies.get(COOKIE)
        session = self.sessions.get(key)
        if session:
            until, token, uid = session
            if (
                await self.access.identity(token, self.resource, "settings") == uid
                and until > time.monotonic()
                and key in self.sessions
            ):
                return uid
            self.sessions.pop(key, None)
        return None

    async def logout(self, request):
        if request.headers.get("Origin") != self.access.origin:
            raise web.HTTPForbidden()
        self.sessions.pop(request.cookies.get(COOKIE), None)
        self.flows.pop(request.cookies.get(FLOW), None)
        reply = web.HTTPSeeOther("/")
        cookie(reply, FLOW, "", 0)
        cookie(reply, COOKIE, "", 0)
        raise reply

    async def redirect(self, request):
        raise web.HTTPFound(page_url(self.service(request), request.query))

    async def view(self, request):
        name = self.service(request) if "service" in request.match_info else None
        try:
            account = await self.account(request)
        except web.HTTPServiceUnavailable:
            return page(
                '<main class="services"><h1>We cannot check your access</h1>'
                "<p>Reload this page in a few minutes. You can still sign out.</p>"
                f"{SIGN_OUT}</main>",
                status=503,
            )
        if name is None:
            return self.home(account is not None)
        if not account:
            return self.start_login(request, page_url(name, request.query))
        nav = f'<nav><a href="/">My services</a>{SIGN_OUT}</nav>'
        members = [k for k, folder in self.pages.items() if folder == self.pages[name]]
        admin = " ".join(k for k in members if "admin" in self.doors[k])
        main = " ".join(k for k in members if "main" in self.doors[k])
        try:
            files = self.check_page(self.pages[name])
        except OSError:
            return page(
                f'{nav}<main class="services"><h1>Settings are unavailable</h1>'
                "<p>Reload this page in a few minutes. If the problem continues, contact the service provider.</p></main>",
                status=503,
            )
        styles = "".join(
            f'<link rel="stylesheet" href="/assets/{name}/{file.name}">' for file in files
        )
        return page(
            nav,
            f"""{styles}
<script type="module" src="/wire.js" data-admin="{admin}" data-main="{main}"></script>""",
        )

    async def wire(self, request):
        name = self.service(request)
        door = request.match_info.get("door", "admin")
        if door not in self.doors[name]:
            raise web.HTTPNotFound()
        if door == "main":
            name += "/main"
        if request.headers.get("Origin") != self.access.origin:
            raise web.HTTPForbidden()
        uid = await self.account(request)
        if not uid:
            raise web.HTTPForbidden()
        async with (
            ClientSession(connector=GatewayConnector(self.access.sockets, uid)) as http,
            http.ws_connect("http://localhost/settings/" + name) as remote,
        ):
            browser = web.WebSocketResponse()
            await browser.prepare(request)

            async def forward(source, target):
                async for msg in source:
                    if msg.type != WSMsgType.TEXT or await self.account(request) != uid:
                        return
                    await target.send_str(msg.data)

            async def watch():
                while await self.account(request) == uid:
                    await asyncio.sleep(10)

            await bridge(forward(browser, remote), forward(remote, browser), watch())
            await browser.close()
            return browser
