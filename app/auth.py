"""Autenticación local con usuario y contraseña (registro automático en el primer login).

Flujo:
  1. Si la base SQLite aún no tiene ningún usuario registrado, el primer inicio de sesión en
     POST /auth/login crea el usuario y guarda el hash PBKDF2-HMAC-SHA256 de su contraseña.
  2. En los siguientes inicios de sesión se validan usuario y contraseña contra ese registro.
  3. La sesión autenticada vive en una cookie firmada (HttpOnly, SameSite=Lax) con vencimiento.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from .storage import now_iso

SESSION_KEY = "user"
STATIC_DIR = Path(__file__).parent / "static"
PBKDF2_ITERATIONS = 600_000
CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


class NotAuthenticated(Exception):
    """El usuario no tiene sesión activa. Las páginas redirigen al login y la API responde 401."""


def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    salt_bytes = salt or os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt_bytes.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters_str, salt_hex, hash_hex = stored.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iters = int(iters_str)
        salt_bytes = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except Exception:  # noqa: BLE001
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, iters)
    return hmac.compare_digest(candidate, expected)


# Hash ficticio precalculado para igualar tiempos cuando el usuario no existe.
_DUMMY_HASH = hash_password("dummy- timing -guard")


@dataclass(frozen=True)
class AuthSettings:
    public_url: str = ""
    session_secret: str = ""
    session_hours: float = 8.0
    allowed_domain: str = ""
    dev_user: str = ""

    @classmethod
    def from_env(cls) -> "AuthSettings":
        return cls(
            public_url=os.getenv("PUBLIC_URL", "").strip().rstrip("/"),
            session_secret=os.getenv("SESSION_SECRET", "").strip(),
            session_hours=float(os.getenv("SESSION_HOURS", "8")),
            allowed_domain=os.getenv("ALLOWED_DOMAIN", "").strip().lower(),
            dev_user=os.getenv("DEV_USER", "").strip().lower(),
        )

    def validate(self) -> None:
        if not (0 < self.session_hours <= 168):
            raise RuntimeError("SESSION_HOURS tiene que estar entre 0 y 168")


def _safe_next(value: Optional[str]) -> str:
    """Solo rutas internas, para evitar open redirects."""
    if value and value.startswith("/") and not value.startswith("//") and "\\" not in value:
        if not value.startswith("/auth/login"):
            return value[:500]
    return "/"


class LoginPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=256)
    next: Optional[str] = Field(default="/", max_length=500)


class Auth:
    def __init__(self, settings: AuthSettings, storage: Any, log: Callable[..., None]):
        self.s = settings
        self.storage = storage
        self.log = log
        self.router = APIRouter(prefix="/auth", include_in_schema=False)
        self._routes()

    def _session_user(self, request: Request) -> Optional[dict[str, Any]]:
        data = request.session.get(SESSION_KEY)
        if not isinstance(data, dict) or not data.get("email"):
            return None
        if int(data.get("exp", 0)) < time.time():
            request.session.clear()
            return None
        return data

    # -- Dependencia para FastAPI ------------------------------------------------
    def current_user(self, request: Request) -> str:
        data = self._session_user(request)
        if data is not None:
            return str(data["email"])
        if self.s.dev_user:
            return self.s.dev_user  # soporte para tests automatizados
        raise NotAuthenticated()

    def profile(self, request: Request) -> dict[str, Any]:
        data = self._session_user(request) or {}
        return {"nombre": data.get("name") or None}

    # -- Rutas -------------------------------------------------------------------
    def _routes(self) -> None:
        r = self.router

        @r.get("/status")
        async def status(request: Request, next: Optional[str] = None):
            return {
                "initialized": self.storage.has_users(),
                "authenticated": self._session_user(request) is not None,
                "next": _safe_next(next),
            }

        @r.get("/login")
        async def login_page(request: Request, next: Optional[str] = None):
            if self._session_user(request) is not None:
                return RedirectResponse(_safe_next(next), status_code=303)
            return FileResponse(STATIC_DIR / "login.html", headers={"Cache-Control": "no-store"})

        @r.post("/login")
        async def login_submit(request: Request, body: LoginPayload):
            raw_username = body.username.strip()
            if not raw_username or CONTROL_CHARS_RE.search(raw_username):
                return JSONResponse({"detail": "Ingresá un usuario válido"}, status_code=400)
            if not body.password:
                return JSONResponse({"detail": "Ingresá una contraseña"}, status_code=400)

            username_key = raw_username.lower()
            display_name = raw_username
            nxt = _safe_next(body.next)

            # Primer login: si no existe ningún usuario aún, se registra con estas credenciales.
            if not self.storage.has_users():
                pw_hash = hash_password(body.password)
                created = self.storage.create_initial_user(
                    username=username_key,
                    password_hash=pw_hash,
                    created_at=now_iso(),
                    display_name=display_name,
                )
                if created is not None:
                    request.session.clear()
                    request.session[SESSION_KEY] = {
                        "email": created["username"],
                        "name": created["display_name"],
                        "exp": int(time.time() + self.s.session_hours * 3600),
                    }
                    self.log("NOTICE", "audit register_first_user", audit={
                        "user": created["username"], "action": "register_first_user",
                    })
                    return JSONResponse({"redirect": nxt, "created": True})

            # Login habitual contra el usuario registrado en SQLite.
            user = self.storage.get_user(username_key)
            if user is None:
                verify_password(body.password, _DUMMY_HASH)
                self.log("WARNING", "Intento de login con usuario inexistente", user=username_key)
                return JSONResponse({"detail": "Usuario o contraseña incorrectos"}, status_code=401)

            if not verify_password(body.password, user["password_hash"]):
                self.log("WARNING", "Contraseña incorrecta en login", user=username_key)
                return JSONResponse({"detail": "Usuario o contraseña incorrectos"}, status_code=401)

            request.session.clear()
            request.session[SESSION_KEY] = {
                "email": user["username"],
                "name": user.get("display_name") or user["username"],
                "exp": int(time.time() + self.s.session_hours * 3600),
            }
            self.log("NOTICE", "audit login", audit={"user": user["username"], "action": "login"})
            return JSONResponse({"redirect": nxt, "created": False})

        @r.post("/logout")
        async def logout(request: Request):
            user = (request.session.get(SESSION_KEY) or {}).get("email")
            request.session.clear()
            if user:
                self.log("NOTICE", "audit logout", audit={"user": user, "action": "logout"})
            return JSONResponse({"redirect": "/auth/login"})


def install_auth_handlers(app, auth: Auth) -> None:
    """Sin sesión: la API responde 401 y las páginas redirigen al login."""
    from starlette.middleware.sessions import SessionMiddleware

    @app.exception_handler(NotAuthenticated)
    async def _not_auth(request: Request, exc: NotAuthenticated):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "No autenticado", "login": "/auth/login"}, status_code=401)
        return RedirectResponse("/auth/login?" + urlencode({"next": request.url.path}), status_code=303)

    secure = auth.s.public_url.startswith("https://")
    secret_key = auth.s.session_secret or auth.storage.get_or_create_secret("session_secret")
    app.add_middleware(
        SessionMiddleware,
        secret_key=secret_key,
        session_cookie="__Host-kanban" if secure else "kanban_session",
        max_age=int(auth.s.session_hours * 3600),
        same_site="lax",
        https_only=secure,
    )
