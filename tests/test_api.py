"""Tests de API y persistencia real en SQLite."""
import importlib
import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.storage import SQLiteStorage

H = {"X-Requested-With": "kanban-semanal"}


class TestKanbanSQLiteAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_kanban.db"
        os.environ["SQLITE_PATH"] = str(self.db_path)
        os.environ.pop("USE_MEMORY_DB", None)
        os.environ.pop("DEV_USER", None)
        os.environ.pop("ALLOWED_DOMAIN", None)

        import app.main as m
        if hasattr(m, "storage"):
            m.storage.close()
        importlib.reload(m)
        self.m = m
        self.client = TestClient(m.app)

        # Primer login: registra usuario 'Admin' y clave 'mi-clave-local'
        r = self.client.post(
            "/auth/login",
            headers=H,
            json={"username": "Admin", "password": "mi-clave-local"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["created"])

    def tearDown(self) -> None:
        self.client.close()
        self.m.storage.close()
        self.tmpdir.cleanup()

    def test_flujo_completo_y_persistencia_sqlite(self) -> None:
        me = self.client.get("/api/me").json()
        self.assertEqual(me["email"], "admin")
        self.assertEqual(me["nombre"], "Admin")

        # CSRF obligatorio en escrituras
        self.assertEqual(self.client.post("/api/tasks", json={"titulo": "x", "semana": "2026-W46"}).status_code, 403)

        # En modo local acepta tanto usuario simple como email en responsable
        r = self.client.post(
            "/api/tasks",
            headers=H,
            json={"titulo": " Revisar firewall ", "semana": "2026-W46", "responsable": "Juan"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        t = r.json()
        self.assertEqual(t["titulo"], "Revisar firewall")
        self.assertEqual(t["responsable"], "juan")

        # Validaciones
        self.assertEqual(
            self.client.post("/api/tasks", headers=H, json={"titulo": "x", "semana": "2026-W46", "eliminado": True}).status_code,
            422,
        )
        self.assertEqual(self.client.get("/api/tasks?semana=2026-46").status_code, 400)

        # Actualizar tarea y pasar pendientes
        r = self.client.patch(f"/api/tasks/{t['id']}", headers=H, json={"estado": "doing", "orden": 500})
        self.assertEqual(r.json()["estado"], "doing")
        self.client.post("/api/tasks", headers=H, json={"titulo": "Hecha", "semana": "2026-W46", "estado": "done"})

        r = self.client.post("/api/tasks/move-pending", headers=H, json={"desde": "2026-W46", "hacia": "2026-W47"})
        self.assertEqual(r.json()["movidas"], 1)
        self.assertEqual(len(self.client.get("/api/tasks?semana=2026-W47").json()), 1)

        # Verificar que otra instancia de SQLiteStorage lee los datos persistidos en disco
        reopened = SQLiteStorage(self.db_path)
        try:
            self.assertTrue(reopened.has_users())
            self.assertEqual(len(reopened.list_week("2026-W47")), 1)
            self.assertEqual(reopened.list_week("2026-W47")[0]["titulo"], "Revisar firewall")
        finally:
            reopened.close()

        # Borrado lógico
        self.assertEqual(self.client.delete(f"/api/tasks/{t['id']}", headers=H).status_code, 204)
        self.assertEqual(self.client.get("/api/tasks?semana=2026-W47").json(), [])
        self.assertEqual(self.client.delete(f"/api/tasks/{t['id']}", headers=H).status_code, 404)

        # Frontend y cabeceras de seguridad
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Content-Security-Policy", r.headers)
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)
        self.assertEqual(self.client.get("/static/login.js").status_code, 200)

    def test_comentarios_orden_y_permisos(self) -> None:
        t = self.client.post("/api/tasks", headers=H, json={"titulo": "Con comentarios", "semana": "2026-W48"}).json()
        for txt in ("primero", "segundo", "tercero"):
            self.assertEqual(
                self.client.post(f"/api/tasks/{t['id']}/comments", headers=H, json={"texto": txt}).status_code,
                201,
            )
        cs = self.client.get(f"/api/tasks/{t['id']}/comments").json()
        self.assertEqual([x["texto"] for x in cs], ["tercero", "segundo", "primero"])
        self.assertEqual(
            self.client.post(f"/api/tasks/{t['id']}/comments", headers=H, json={"texto": "   "}).status_code,
            422,
        )
        self.assertEqual(self.client.get("/api/tasks?semana=2026-W48").json()[0]["comentarios"], 3)

        # Simular comentario de otro autor en SQLite -> no puede borrarlo
        with self.m.storage._conn:
            self.m.storage._conn.execute("UPDATE comments SET autor = ? WHERE id = ?", ("otro", cs[0]["id"]))
        self.assertEqual(self.client.delete(f"/api/tasks/{t['id']}/comments/{cs[0]['id']}", headers=H).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/tasks/{t['id']}/comments/{cs[1]['id']}", headers=H).status_code, 204)
        self.assertEqual([x["texto"] for x in self.client.get(f"/api/tasks/{t['id']}/comments").json()], ["tercero", "primero"])
        self.assertEqual(self.client.get("/api/tasks?semana=2026-W48").json()[0]["comentarios"], 2)

    def test_columnas(self) -> None:
        cols = self.client.get("/api/columns").json()
        self.assertEqual([x["id"] for x in cols], ["todo", "doing", "done"])
        r = self.client.post("/api/columns", headers=H, json={"nombre": "Bloqueado", "color": "rojo"})
        self.assertEqual(r.status_code, 201, r.text)
        bloq = r.json()["id"]
        self.assertEqual(self.client.post("/api/columns", headers=H, json={"nombre": "bloqueado"}).status_code, 409)
        self.assertEqual(self.client.post("/api/columns", headers=H, json={"nombre": "X", "color": "fucsia"}).status_code, 422)

        # Reordenar
        r = self.client.put("/api/columns/order", headers=H, json={"ids": ["todo", bloq, "doing", "done"]})
        self.assertEqual([x["id"] for x in r.json()], ["todo", bloq, "doing", "done"])
        self.assertEqual(self.client.put("/api/columns/order", headers=H, json={"ids": ["todo", "doing"]}).status_code, 409)

        # Tarea en columna nueva
        t = self.client.post("/api/tasks", headers=H, json={"titulo": "Esperando proveedor", "semana": "2026-W49", "estado": bloq}).json()
        self.assertEqual(self.client.post("/api/tasks", headers=H, json={"titulo": "x", "semana": "2026-W49", "estado": "nope"}).status_code, 400)
        self.assertEqual(self.client.patch(f"/api/tasks/{t['id']}", headers=H, json={"estado": "nope"}).status_code, 400)
        self.assertEqual(self.client.delete(f"/api/columns/{bloq}", headers=H).status_code, 409)

        # Renombrar y marcar final
        r = self.client.patch(f"/api/columns/{bloq}", headers=H, json={"nombre": "Cerrado por proveedor", "final": True})
        self.assertIs(r.json()["final"], True)
        self.assertEqual(
            self.client.post("/api/tasks/move-pending", headers=H, json={"desde": "2026-W49", "hacia": "2026-W50"}).json()["movidas"],
            0,
        )
        self.client.patch(f"/api/tasks/{t['id']}", headers=H, json={"estado": "todo"})
        self.assertEqual(self.client.delete(f"/api/columns/{bloq}", headers=H).status_code, 204)
        self.assertEqual([x["id"] for x in self.client.get("/api/columns").json()], ["todo", "doing", "done"])

    def test_adjuntos_en_descripcion_y_comentarios(self) -> None:
        t = self.client.post("/api/tasks", headers=H, json={"titulo": "Con adjuntos", "semana": "2026-W51"}).json()
        self.assertEqual(t["adjuntos"], 0)

        # Archivo vacío rechazado
        self.assertEqual(
            self.client.post(
                f"/api/tasks/{t['id']}/attachments",
                headers={**H, "X-Filename": "vacio.txt", "Content-Type": "text/plain"},
                content=b"",
            ).status_code,
            400,
        )

        # 1. Adjuntar imagen y archivo HTML potencialmente peligroso en la descripción
        png_bytes = b"\x89PNG\r\n\x1a\nfake-png-content"
        r_img = self.client.post(
            f"/api/tasks/{t['id']}/attachments",
            headers={**H, "X-Filename": "../../captura%20red.png", "Content-Type": "image/png"},
            content=png_bytes,
        )
        self.assertEqual(r_img.status_code, 201, r_img.text)
        att_img = r_img.json()
        self.assertEqual(att_img["nombre"], "captura red.png")
        self.assertTrue(att_img["esImagen"])
        self.assertEqual(att_img["tamano"], len(png_bytes))

        html_bytes = b"<script>alert(1)</script>"
        r_doc = self.client.post(
            f"/api/tasks/{t['id']}/attachments",
            headers={**H, "X-Filename": "reporte.html", "Content-Type": "text/html"},
            content=html_bytes,
        )
        self.assertEqual(r_doc.status_code, 201, r_doc.text)
        att_doc = r_doc.json()
        self.assertFalse(att_doc["esImagen"])

        # Imagen se sirve inline por defecto y attachment con ?download=1; HTML siempre attachment
        get_img = self.client.get(f"/api/tasks/{t['id']}/attachments/{att_img['id']}")
        self.assertEqual(get_img.status_code, 200)
        self.assertEqual(get_img.content, png_bytes)
        self.assertTrue(get_img.headers["content-disposition"].startswith("inline;"))

        get_img_dl = self.client.get(f"/api/tasks/{t['id']}/attachments/{att_img['id']}?download=1")
        self.assertTrue(get_img_dl.headers["content-disposition"].startswith("attachment;"))

        get_doc = self.client.get(f"/api/tasks/{t['id']}/attachments/{att_doc['id']}")
        self.assertEqual(get_doc.status_code, 200)
        self.assertEqual(get_doc.content, html_bytes)
        self.assertTrue(get_doc.headers["content-disposition"].startswith("attachment;"))
        self.assertEqual(get_doc.headers["content-type"], "application/octet-stream")

        # 2. Comentario solo con archivo adjunto (sin texto)
        r_c = self.client.post(
            f"/api/tasks/{t['id']}/comments",
            headers=H,
            json={"texto": "", "conAdjuntos": True},
        )
        self.assertEqual(r_c.status_code, 201, r_c.text)
        cid = r_c.json()["id"]

        pdf_bytes = b"%PDF-1.4 evidencia"
        r_c_att = self.client.post(
            f"/api/tasks/{t['id']}/comments/{cid}/attachments",
            headers={**H, "X-Filename": "evidencia.pdf", "Content-Type": "application/pdf"},
            content=pdf_bytes,
        )
        self.assertEqual(r_c_att.status_code, 201, r_c_att.text)
        c_att = r_c_att.json()

        # Verificar separación: descripción tiene 2 adjuntos, comentario tiene 1, tarea suma 3
        self.assertEqual(len(self.client.get(f"/api/tasks/{t['id']}/attachments").json()), 2)
        comments = self.client.get(f"/api/tasks/{t['id']}/comments").json()
        self.assertEqual(len(comments), 1)
        self.assertEqual(len(comments[0]["adjuntos"]), 1)
        self.assertEqual(comments[0]["adjuntos"][0]["nombre"], "evidencia.pdf")
        self.assertEqual(self.client.get("/api/tasks?semana=2026-W51").json()[0]["adjuntos"], 3)

        # Permisos: otro usuario no puede borrar adjunto de comentario ajeno
        with self.m.storage._conn:
            self.m.storage._conn.execute("UPDATE attachments SET autor = ? WHERE id = ?", ("otro", c_att["id"]))
        self.assertEqual(
            self.client.delete(f"/api/tasks/{t['id']}/attachments/{c_att['id']}", headers=H).status_code,
            403,
        )

        # Al borrar el comentario, se borra también su adjunto en disco y baja el contador a 2
        self.assertEqual(self.client.delete(f"/api/tasks/{t['id']}/comments/{cid}", headers=H).status_code, 204)
        self.assertEqual(self.client.get("/api/tasks?semana=2026-W51").json()[0]["adjuntos"], 2)
        self.assertFalse((self.m.storage.attachments_dir / c_att["id"]).exists())
        self.assertEqual(self.client.get(f"/api/tasks/{t['id']}/attachments/{c_att['id']}").status_code, 404)

        # Borrar adjunto de la descripción baja el contador a 1 y limpia disco
        self.assertEqual(self.client.delete(f"/api/tasks/{t['id']}/attachments/{att_doc['id']}", headers=H).status_code, 204)
        self.assertEqual(self.client.get("/api/tasks?semana=2026-W51").json()[0]["adjuntos"], 1)
        self.assertFalse((self.m.storage.attachments_dir / att_doc["id"]).exists())

        # Límite de tamaño (413)
        orig_limit = self.m.MAX_UPLOAD_BYTES
        self.m.MAX_UPLOAD_BYTES = 10
        try:
            r_big = self.client.post(
                f"/api/tasks/{t['id']}/attachments",
                headers={**H, "X-Filename": "grande.bin"},
                content=b"0123456789ABCDEF",
            )
            self.assertEqual(r_big.status_code, 413)
        finally:
            self.m.MAX_UPLOAD_BYTES = orig_limit

        # Borrar la tarea limpia también los archivos restantes del disco
        self.assertTrue((self.m.storage.attachments_dir / att_img["id"]).exists())
        self.assertEqual(self.client.delete(f"/api/tasks/{t['id']}", headers=H).status_code, 204)
        self.assertFalse((self.m.storage.attachments_dir / att_img["id"]).exists())


if __name__ == "__main__":
    unittest.main()
