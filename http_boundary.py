"""Single-owner HTTP boundary; not project ACLs or multi-user identity.

Loopback without a token retains trusted-local compatibility. A configured
token protects the entire HTTP application, including MCP session requests.
No secret is generated, printed, persisted or accepted as a tool parameter.
"""
import hmac
import ipaddress
import re

TOKEN_ENV = "MEMERY_HTTP_TOKEN"


def local_bind_host(host: str) -> str:
    """Never expose the unauthenticated local database on a network interface."""
    if host == "localhost":
        return "127.0.0.1"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise ValueError("HTTP requires a numeric loopback address or localhost") from None
    # Python versions differ in their treatment of IPv4-mapped IPv6.
    # Accept only native loopback addresses, never mapped or scoped forms.
    if (not address.is_loopback or "%" in host
            or (isinstance(address, ipaddress.IPv6Address)
                and address.ipv4_mapped is not None)):
        raise ValueError("Direct HTTP must bind to loopback; use a trusted TLS gateway")
    return str(address)


def validate_owner_token(token: str | None) -> bytes | None:
    if token is None:
        return None
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,512}", token):
        raise ValueError("MEMERY_HTTP_TOKEN must contain 32-512 URL-safe ASCII characters")
    return token.encode("ascii")


class OwnerBearerBoundary:
    def __init__(self, app, token: bytes):
        self.app = app
        self._token = token

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            raise RuntimeError("Unsupported HTTP boundary scope")
        headers = [v for k, v in scope.get("headers", []) if k.lower() == b"authorization"]
        parts = headers[0].split(b" ") if len(headers) == 1 else []
        if (len(parts) == 2 and parts[0].lower() == b"bearer"
                and hmac.compare_digest(parts[1], self._token)):
            # Do not pass the owner credential into the application or its logs.
            clean_scope = dict(scope, headers=[
                (k, v) for k, v in scope.get("headers", [])
                if k.lower() != b"authorization"
            ])
            async def private_send(message):
                if message["type"] == "http.response.start":
                    # Keep existing stream/cache directives, but require all
                    # authenticated responses to be non-storable by caches.
                    message = dict(message, headers=[
                        *message.get("headers", []),
                        (b"cache-control", b"no-store"),
                    ])
                await send(message)

            await self.app(clean_scope, receive, private_send)
            return
        await send({"type": "http.response.start", "status": 401, "headers": [
            (b"www-authenticate", b"Bearer"),
            (b"cache-control", b"no-store"),
            (b"content-type", b"text/plain; charset=utf-8"),
        ]})
        await send({"type": "http.response.body", "body": b"Unauthorized"})


def protect_http_app(app, token: bytes | None):
    return app if token is None else OwnerBearerBoundary(app, token)
