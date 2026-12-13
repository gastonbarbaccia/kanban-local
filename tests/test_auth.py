"""Tests del login local y creación de credenciales en el primer ingreso."""
import tempfile
import unittest
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

import app.auth as auth_mod
from app.auth import Auth, AuthSettings, _safe_next, hash_password, install_auth_handlers, verify_password
from app.storage import SQLiteStorage


class TestLocalAuth(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.storage = SQLiteStorage(Path(self.tmpdir.name) / "auth.db")
        self.logs: list = []
        settings = AuthSettings(public_url="http://localhost:8080", session_hours=8)
        self.auth = Auth(settings, self.storage, lambda *a, **k: self.logs.append((a, k)))

        app = FastAPI()
        install_auth_handlers(app, self.auth)
        app.include_router(self.auth.router)

        @app.get("/api/me")
        def me(request: Request, user: str = Depends(self.auth.current_user)):
            return {"email": user, **self.auth.profile(request)}

        @app.get("/")
        def index(user: str = Depends(self.auth.current_user)):
            return {"ok": user}

        self.client = TestClient(app, base_url="http://localhost:8080", follow_redirects=False)

    def tearDown(self) -> None:
        self.storage.close()
        self.tmpdir.cleanup()

    def test_hash_y_verificacion_password(self) -> None:
        h = hash_password("Secreta123!")
        self.assertTrue(verify_password("Secreta123!", h))
        self.assertFalse(verify_password("OtraClave", h))
        self.assertFalse(verify_password("Secreta123!", "formato-invalido"))

    def test_safe_next(self) -> None:
        self.assertEqual(_safe_next("/?semana=2026-W50"), "/?semana=2026-W50")
        for bad in ("https://evil.com", "//evil.com", "/\\evil.com", "/auth/login", None, ""):
            self.assertEqual(_safe_next(bad), "/")

    def test_sin_sesion_redirige_y_api_401(self) -> None:
        self.assertEqual(self.client.get("/api/me").status_code, 401)
        r = self.client.get("/")
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith("/auth/login"))
        st = self.client.get("/auth/status").json()
        self.assertEqual(st, {"initialized": False, "authenticated": False, "next": "/"})

    def test_primer_login_registra_credenciales_y_bloquea_otros_usuarios(self) -> None:
        # 1. Primer login crea usuario y sesión
        r = self.client.post(
            "/auth/login",
            json={"username": "Gaston", "password": "clave-inicial", "next": "/?semana=2026-W50"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"redirect": "/?semana=2026-W50", "created": True})
        self.assertIn("kanban_session", r.headers.get("set-cookie", ""))

        self.assertEqual(self.client.get("/api/me").json(), {"email": "gaston", "nombre": "Gaston"})
        self.assertTrue(self.client.get("/auth/status").json()["initialized"])
        self.assertTrue(self.client.get("/auth/status").json()["authenticated"])

        # Si ya tiene sesión, GET /auth/login redirige al tablero
        r_login_page = self.client.get("/auth/login")
        self.assertEqual(r_login_page.status_code, 303)

        # 2. Logout cierra sesión pero mantiene el usuario registrado en SQLite
        r_out = self.client.post("/auth/logout")
        self.assertEqual(r_out.json(), {"redirect": "/auth/login"})
        self.assertEqual(self.client.get("/api/me").status_code, 401)
        self.assertEqual(
            self.client.get("/auth/status").json(),
            {"initialized": True, "authenticated": False, "next": "/"},
        )

        # 3. Otro usuario no puede registrarse ni entrar
        r_other = self.client.post("/auth/login", json={"username": "intruso", "password": "123"})
        self.assertEqual(r_other.status_code, 401)
        self.assertEqual(self.client.get("/api/me").status_code, 401)

        # 4. Contraseña incorrecta para el usuario registrado da 401
        r_bad_pw = self.client.post("/auth/login", json={"username": "gaston", "password": "mal"})
        self.assertEqual(r_bad_pw.status_code, 401)

        # 5. Login correcto (case-insensitive en usuario) vuelve a autenticar
        r_ok = self.client.post("/auth/login", json={"username": "GASTON", "password": "clave-inicial", "next": "https://evil.com"})
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.json(), {"redirect": "/", "created": False})
        self.assertEqual(self.client.get("/api/me").json(), {"email": "gaston", "nombre": "Gaston"})

    def test_sesion_vencida(self) -> None:
        self.client.post("/auth/login", json={"username": "ana", "password": "123"})
        self.assertEqual(self.client.get("/api/me").status_code, 200)
        real_time = auth_mod.time.time
        auth_mod.time.time = lambda: real_time() + 9 * 3600
        try:
            self.assertEqual(self.client.get("/api/me").status_code, 401)
        finally:
            auth_mod.time.time = real_time


if __name__ == "__main__":
    unittest.main()
