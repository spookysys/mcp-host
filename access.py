"""Authenticate requests before selecting a private gateway."""

import argparse
import os
import ssl
import time
from pathlib import Path

from aiohttp import (
    BasicAuth,
    ClientError,
    ClientSession,
    ClientTimeout,
    DummyCookieJar,
    TCPConnector,
    web,
)

from host import check_users, endpoint, read, services
from settings import Settings
from transport import GatewayConnector


def assignments(path):
    users = read(path)
    check_users(users)
    return {(u["issuer"], u["subject"]): u["uid"] for u in users}


class Access:
    def __init__(self, config, users, sockets):
        self.users = users
        self.sockets = sockets
        self.origin = config["origin"]
        self.issuer = config["issuer"]
        self.introspection = config["introspection"]
        self.services = services(config)
        secret = os.environ.get("MCP_CLIENT_SECRET")
        if not secret:
            raise ValueError("Set MCP_CLIENT_SECRET for the access service")
        self.auth = BasicAuth(config["client_id"], secret)
        for url in (self.origin, self.issuer, self.introspection):
            if not url.startswith("https://"):
                raise ValueError("Use HTTPS")
        if "assets" not in config and any(info["settings"] for info in self.services.values()):
            raise ValueError("Supply the assets directory for the selected settings pages")
        directory = "assets" in config or any(info["publish"] for info in self.services.values())
        self.settings = Settings(self, config) if directory else None
        if not any(issuer == self.issuer for issuer, _ in assignments(users)):
            raise ValueError("No account uses the configured issuer")

    async def lifetime(self, app):
        async with ClientSession(
            connector=TCPConnector(ssl=ssl.create_default_context()),
            cookie_jar=DummyCookieJar(),
            timeout=ClientTimeout(total=5),
        ) as http:
            self.http = http
            yield

    def resource(self, request):
        name = request.match_info["service"]
        if name not in self.services:
            raise web.HTTPNotFound()
        return endpoint(self.origin, name)

    async def metadata(self, request):
        return web.json_response(
            {
                "resource": self.resource(request),
                "authorization_servers": [self.issuer],
                "scopes_supported": ["mcp"],
            }
        )

    async def identity(self, token, resource, scope):
        try:
            async with self.http.post(
                self.introspection, auth=self.auth, data={"token": token}, allow_redirects=False
            ) as response:
                if response.status != 200:
                    raise web.HTTPServiceUnavailable()
                claims = await response.json()
            users = assignments(self.users)
        except (ClientError, OSError, ValueError, TypeError, KeyError):
            raise web.HTTPServiceUnavailable()
        if not isinstance(claims, dict):
            return None
        aud = claims.get("aud")
        exp = claims.get("exp")
        sub = claims.get("sub")
        scopes = claims.get("scope")
        if (
            claims.get("active") is True
            and claims.get("iss") == self.issuer
            and isinstance(sub, str)
            and type(exp) in (float, int)
            and exp > time.time()
            and (aud == resource or isinstance(aud, list) and resource in aud)
            and isinstance(scopes, str)
            and scope in scopes.split()
        ):
            return users.get((self.issuer, sub))
        return None

    async def agent(self, request):
        resource = self.resource(request)
        if "Origin" in request.headers:
            raise web.HTTPForbidden()
        auth = request.headers.getall("Authorization", [])
        if len(auth) == 1 and auth[0].startswith("Bearer "):
            # A grant can expire or be revoked while the request body arrives.
            body = await request.read()
            token = auth[0][7:]
            uid = await self.identity(token, resource, "mcp")
            if uid:
                reply = await self.relay(request, uid, body)
                if not reply.body:
                    return reply
                # A call can wait for approval. Do not invite a login or retry after it ran.
                try:
                    if await self.identity(token, resource, "mcp") == uid:
                        return reply
                except web.HTTPServiceUnavailable:
                    pass
                raise web.HTTPForbidden(
                    text="Cannot confirm access. Check whether the action completed before trying again."
                )
        meta = self.origin + "/.well-known/oauth-protected-resource" + request.path
        raise web.HTTPUnauthorized(
            headers={"WWW-Authenticate": f'Bearer resource_metadata="{meta}"'}
        )

    async def relay(self, request, uid, body):
        name = request.match_info["service"]
        headers = {
            k: request.headers[k]
            for k in ("Content-Type", "Mcp-Session-Id", "MCP-Protocol-Version")
            if k in request.headers
        }
        try:
            async with (
                ClientSession(
                    connector=GatewayConnector(self.sockets, uid), timeout=ClientTimeout(total=155)
                ) as gateway,
                gateway.request(
                    request.method,
                    "http://localhost/mcp/" + name,
                    data=body,
                    headers=headers,
                    allow_redirects=False,
                ) as reply,
            ):
                output = {
                    k: reply.headers[k]
                    for k in ("Content-Type", "Mcp-Session-Id")
                    if k in reply.headers
                }
                return web.Response(status=reply.status, body=await reply.read(), headers=output)
        except (ClientError, OSError):
            raise web.HTTPBadGateway(text="Service unavailable")

    def application(self):
        app = web.Application()
        app.cleanup_ctx.append(self.lifetime)
        route = "/mcp/{service:[a-zA-Z0-9_-]+}"
        app.router.add_get("/.well-known/oauth-protected-resource" + route, self.metadata)
        for method in ("POST", "DELETE"):
            app.router.add_route(method, route, self.agent)
        if self.settings:
            self.settings.routes(app)
        return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("config", "users", "sockets", "listener"):
        parser.add_argument(name, type=Path)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check configuration and settings files without listening",
    )
    args = parser.parse_args()
    try:
        access = Access(read(args.config), args.users, args.sockets)
        if args.check:
            if access.settings:
                if not access.settings.pages:
                    access.settings.check_page()
                for folder in sorted(set(access.settings.pages.values())):
                    access.settings.check_page(folder)
                    print(folder)
            print("Configuration and selected settings files passed.")
            raise SystemExit
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.error(str(error))
    web.run_app(access.application(), path=str(args.listener), access_log=None)
