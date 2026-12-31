"""Sign-in routes and the "who is calling" checks, shared by the main app and the builder."""
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from types import SimpleNamespace

import segno
from fastapi import Depends, Request
from fastapi.responses import FileResponse, JSONResponse

from chassis_app import auth, store

COOKIE = "chassis_session"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")


class ApiError(Exception):
    def __init__(self, status, code, message, **details):
        self.status, self.code, self.message, self.details = status, code, message, details


class RateLimiter:
    """Counts requests per caller over the last minute. Kept in memory, per server process."""

    def __init__(self):
        self._hits, self._lock = defaultdict(deque), threading.Lock()

    def check(self, name, who, per_minute):
        limit = int(os.environ.get(f"CHASSIS_LIMIT_{name.upper()}", per_minute))
        now, key = time.monotonic(), (name, who)
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= now - 60:
                hits.popleft()
            if len(hits) >= limit:
                raise ApiError(429, "rate_limited", "Too many requests. Wait a minute and try again.")
            hits.append(now)


def usable_text(value, limit=2000):
    """Plain text that can be stored and compared: a string, not too long, with no half characters."""
    if not isinstance(value, str) or len(value) > limit:
        return False
    try:
        value.encode("utf-8")
    except UnicodeError:
        return False
    return True


def same_token(sent, real):
    """Compare two tokens in constant time. Odd bytes in what was sent mean "no", never an error."""
    return secrets.compare_digest(str(sent).encode("utf-8", "surrogatepass"), str(real).encode("utf-8"))


async def body(request):
    try:
        data = await request.json()
    except Exception:
        raise ApiError(400, "invalid", "Send JSON.")
    if not isinstance(data, dict):
        raise ApiError(400, "invalid", "Send a JSON object.")
    return data


def install(app, connection, web_dir, *, extra_session=None):
    """Add error handling, security headers, sign-in routes and account self-service to an app."""
    secure_cookie = os.environ.get("CHASSIS_INSECURE_COOKIE") != "1"
    limiter = RateLimiter()

    @app.exception_handler(ApiError)
    async def api_error(_request, exc):
        return JSONResponse({"error": {"code": exc.code, "message": exc.message, **exc.details}}, status_code=exc.status)

    @app.exception_handler(store.StoreError)
    async def store_error(_request, exc):
        return JSONResponse({"error": {"code": exc.code, "message": str(exc), **exc.details}}, status_code=exc.status)

    @app.exception_handler(auth.AuthError)
    async def auth_error(_request, exc):
        return JSONResponse({"error": {"code": "auth", "message": str(exc)}}, status_code=exc.status)

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if not request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "private, no-store"
        return response

    def account(request: Request):
        """Who is calling: a signed-in person (cookie) or an agent (key)."""
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            found = auth.from_agent_key(connection, header[7:].strip())
            if found is None:
                raise ApiError(401, "auth", "That agent key is not valid.")
            if request.method not in ("GET", "HEAD"):
                limiter.check("agent_writes", found["id"], 60)
            return found
        found = auth.from_session(connection, request.cookies.get(COOKIE))
        if found is None:
            raise ApiError(401, "auth", "Sign in to continue.")
        who, csrf = found
        if request.method not in ("GET", "HEAD"):
            if not same_token(request.headers.get("x-chassis-csrf", ""), csrf):
                raise ApiError(403, "csrf", "This request did not come from the Chassis page.")
            limiter.check("writes", who["id"], 600)
        return who

    def signed_in_person(who=Depends(account)):
        if who["kind"] != "person":
            raise ApiError(403, "forbidden", "Agents use the agent endpoints only.")
        return who

    def person(who=Depends(signed_in_person)):
        if os.environ.get("CHASSIS_REQUIRE_TWO_STEP") == "1" and not who["two_step"]:
            raise ApiError(403, "two_step_required", "Set up two-step login to continue.")
        if who["two_step"] and not who.get("strong_session"):
            raise ApiError(401, "auth", "Sign in again with your code.")  # a session from before two-step was switched on
        return who

    def admin(who=Depends(person)):
        if who["role"] != "admin":
            raise ApiError(403, "forbidden", "Only an admin can do that.")
        return who

    def agent(who=Depends(account)):
        if who["kind"] != "agent":
            raise ApiError(403, "forbidden", "This endpoint is for agents.")
        return who

    def with_cookie(token, payload):
        response = JSONResponse(payload)
        response.set_cookie(COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=secure_cookie, path="/")
        return response

    def throttle_sign_in(request, email=None):
        """Slow down guessing: per address the request came from, and per account whatever the address."""
        limiter.check("login_ip", request.client.host if request.client else "unknown", 20)
        if email:
            limiter.check("login_email", str(email).strip().lower()[:200], 10)

    @app.post("/api/login")
    async def login(request: Request):
        data = await body(request)
        throttle_sign_in(request, data.get("email"))
        email, password = data.get("email"), data.get("password")
        if not usable_text(email) or not usable_text(password):
            # Odd input gets the same answer whether or not the email is known, never a crash.
            raise auth.AuthError("That email or password is not right.")
        token, csrf, who = auth.login(connection, email, password)
        if token is None:
            return JSONResponse(who)  # the password was right; a code is needed next
        return with_cookie(token, {"account": who, "csrf": csrf})

    @app.post("/api/login/verify")
    async def login_verify(request: Request):
        data = await body(request)
        throttle_sign_in(request)
        if not usable_text(data.get("ticket")) or not usable_text(data.get("code")):
            raise auth.AuthError("That code is not right.")
        token, csrf, who = auth.verify_two_step(connection, data.get("ticket"), data.get("code"))
        return with_cookie(token, {"account": who, "csrf": csrf})

    @app.post("/api/logout")
    def logout(request: Request):
        found = auth.from_session(connection, request.cookies.get(COOKIE))
        if found is not None and not same_token(request.headers.get("x-chassis-csrf", ""), found[1]):
            raise ApiError(403, "csrf", "This request did not come from the Chassis page.")
        auth.logout(connection, request.cookies.get(COOKIE))
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE, path="/")
        return response

    @app.get("/api/session")
    def session(request: Request):
        found = auth.from_session(connection, request.cookies.get(COOKIE))
        if found is None:
            raise ApiError(401, "auth", "Sign in to continue.")
        who, csrf = found
        required = os.environ.get("CHASSIS_REQUIRE_TWO_STEP") == "1"
        payload = {"account": who, "csrf": csrf, "can_write": who["role"] in ("admin", "editor"),
                   "two_step_required": required, "must_set_up_two_step": required and not who["two_step"]}
        return payload | (extra_session() if extra_session else {})

    # ---- things a signed-in person does for their own account ----
    @app.post("/api/me/password")
    async def my_password(request: Request, who=Depends(signed_in_person)):
        data = await body(request)
        auth.change_own_password(connection, who["id"], data.get("current"), data.get("new"))
        return {"ok": True}

    @app.post("/api/me/two-step/start")
    async def two_step_start(request: Request, who=Depends(signed_in_person)):
        auth.verify_password(connection, who["id"], (await body(request)).get("password"))  # a session alone is not enough
        secret, link = auth.two_step_start(connection, who["id"])
        return {"secret": secret, "link": link, "qr_svg": segno.make(link, error="m").svg_inline(scale=5, border=2)}

    @app.post("/api/me/two-step/confirm")
    async def two_step_confirm(request: Request, who=Depends(signed_in_person)):
        codes = auth.two_step_confirm(connection, who["id"], (await body(request)).get("code"))
        return {"recovery_codes": codes, "note": "Each recovery code works once. Keep them somewhere safe."}

    @app.post("/api/me/two-step/off")
    async def two_step_off(request: Request, who=Depends(signed_in_person)):
        data = await body(request)
        if os.environ.get("CHASSIS_REQUIRE_TWO_STEP") == "1":
            raise ApiError(400, "invalid", "Two-step login is required here. An admin can reset it for you.")
        auth.verify_password(connection, who["id"], data.get("password"))
        auth.two_step_off(connection, who["id"])
        return {"ok": True}

    @app.get("/login")
    def login_page():
        return FileResponse(web_dir / "login.html")

    def limited(name, per_minute):
        """A check to add to a costly endpoint: at most this many calls a minute per person."""
        def check(who=Depends(person)):
            limiter.check(name, who["id"], per_minute)
            return who
        return check

    return SimpleNamespace(account=account, signed_in_person=signed_in_person, person=person, admin=admin, agent=agent,
                           limited=limited, limiter=limiter, connection=connection)
