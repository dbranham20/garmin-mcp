"""The consent page Claude sends the user to while connecting: /connect.

Every connection must enter SETUP_SECRET. That is the only proof that the person connecting is the owner,
so it is never skipped. If a service adds its own sign-in later, add it after this check, not instead of it.
"""

from __future__ import annotations

import hmac
import secrets
from html import escape
from typing import Any
from urllib.parse import parse_qs, urlsplit

from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

import oauth
from config import Config

FORM_COOKIE = "connect_form"
FORM_SECONDS = 600
MAX_FORM_BYTES = 4096
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
    "frame-ancestors 'none'",
}


def page(title: str, message: str, status: int = 200, extra: str = "") -> HTMLResponse:
    """Every value interpolated here must already be escaped, except the trusted `extra` markup."""
    body = (
        '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        f"<title>{escape(title)}</title>"
        '<body style="font-family:system-ui;max-width:32rem;margin:3rem auto;padding:0 1rem">'
        f"<h1>{escape(title)}</h1><p>{escape(message)}</p>{extra}"
    )
    return HTMLResponse(body, status_code=status, headers=HEADERS)


def same(a: str, b: str) -> bool:
    """Constant-time comparison for secrets and tokens."""
    return hmac.compare_digest(a.encode(), b.encode())


class SignIn:
    def __init__(self, config: Config, provider: oauth.Provider):
        self.config, self.provider = config, provider
        self.title = f"Connect {config.name}"

    def _code_matches(self, supplied: str) -> bool:
        # Never match while the server is misconfigured: an empty secret must not equal an empty code.
        return not self.config.sign_in_problems() and same(supplied.strip(), self.config.setup_secret)

    def _consent(self, request_id: str, waiting: dict[str, Any], status: int = 200, error: str = "") -> Response:
        target = urlsplit(str(waiting["params"].redirect_uri))
        local = target.hostname in ("localhost", "127.0.0.1")
        warning = (
            "<p><strong>This sends access to a program on this computer.</strong> Continue only if you "
            "just started connecting from Claude Code.</p>"
            if local
            else ""
        )
        form_token = secrets.token_urlsafe(32)
        extra = (
            f"<p>Access will be sent to <strong>{escape(target.hostname or '')}</strong>. "
            "Continue only if you just added this connector yourself.</p>"
            f"{warning}<p style='color:#b00'>{escape(error)}</p>"
            '<form method="post" action="/connect">'
            f'<input type="hidden" name="request" value="{escape(request_id)}">'
            f'<input type="hidden" name="form_token" value="{form_token}">'
            '<p><label>Setup code <input type="password" name="setup_code" autocomplete="off"></label></p>'
            "<p>The SETUP_SECRET from your server's variables.</p>"
            '<button type="submit" name="action" value="allow">Allow</button> '
            '<button type="submit" name="action" value="deny">Deny</button></form>'
        )
        response = page(self.title, f"{waiting['client_name']} wants to read data from this server.", status, extra)
        response.set_cookie(
            FORM_COOKIE, form_token, max_age=FORM_SECONDS, path="/connect", secure=True, httponly=True, samesite="lax"
        )
        return response

    async def connect(self, request: Request) -> Response:
        if request.method == "GET":
            form = {"request": request.query_params.get("request", "")}
        else:
            raw = (await request.body())[:MAX_FORM_BYTES].decode(errors="replace")
            form = {k: v[0] for k, v in parse_qs(raw).items()}
        request_id = form.get("request", "")
        waiting = self.provider.waiting(request_id)
        if not waiting:
            return page(self.title, "This request has expired. Start connecting again from Claude.", 400)
        if request.method == "GET":
            return self._consent(request_id, waiting)

        # The form must come from the page this browser was shown, so another site can't submit it.
        token = form.get("form_token", "")
        if not token or not same(token, request.cookies.get(FORM_COOKIE, "")):
            return self._consent(request_id, waiting, 400, "Please confirm again.")

        if form.get("action") == "deny":
            target = self.provider.deny(request_id)
        elif self._code_matches(form.get("setup_code", "")):
            target = self.provider.approve(request_id)
        else:
            return self._consent(request_id, waiting, 403, "That setup code doesn't match.")
        if not target:
            return page(self.title, "This request has expired. Start connecting again from Claude.", 400)
        response = RedirectResponse(target, status_code=303, headers=HEADERS)
        response.delete_cookie(FORM_COOKIE, path="/connect")
        return response
