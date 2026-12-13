"""Tests del directorio opcional y validación de dominio."""
import os
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth import AuthSettings
from app.directory import Directory


class TestDirectory(unittest.TestCase):
    def test_deshabilitado_en_modo_local(self) -> None:
        d = Directory(AuthSettings(), lambda *a, **k: None)
        self.assertFalse(d.enabled)
        self.assertIsNone(d.people())
        self.assertIsNone(d.lookup())

    def test_check_responsable_y_api_people(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["SQLITE_PATH"] = str(Path(tmp) / "dir.db")
            os.environ["DEV_USER"] = "ana"
            import importlib
            import app.main as m
            if hasattr(m, "storage"):
                m.storage.close()
            importlib.reload(m)
            try:
                r = TestClient(m.app).get("/api/people")
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.json(), {"disponible": False, "personas": []})

                orig_lookup = m.directory.lookup
                m.directory.lookup = lambda: {"ana": "Ana"}
                try:
                    m.check_responsable("ana")
                    m.check_responsable("")
                    m.check_responsable("viejo", "viejo")
                    with self.assertRaises(HTTPException) as ctx:
                        m.check_responsable("otro")
                    self.assertEqual(ctx.exception.status_code, 400)
                finally:
                    m.directory.lookup = orig_lookup
            finally:
                m.storage.close()
                os.environ.pop("DEV_USER", None)


if __name__ == "__main__":
    unittest.main()
