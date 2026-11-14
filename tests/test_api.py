import os
os.environ["USE_MEMORY_DB"] = "1"
os.environ["DEV_USER"] = "ana@banco.com"
os.environ["ALLOWED_DOMAIN"] = "banco.com"
from fastapi.testclient import TestClient
from app.main import app

c = TestClient(app)
H = {"X-Requested-With": "kanban-semanal"}

def test_flujo():
    assert c.get("/api/me").json()["email"] == "ana@banco.com"
    # CSRF
    assert c.post("/api/tasks", json={"titulo": "x", "semana": "2026-W46"}).status_code == 403
    r = c.post("/api/tasks", headers=H, json={"titulo": " Revisar firewall ", "semana": "2026-W46", "responsable": "Juan@banco.com"})
    assert r.status_code == 201, r.text
    t = r.json(); assert t["titulo"] == "Revisar firewall" and t["responsable"] == "juan@banco.com"
    # dominio ajeno
    assert c.post("/api/tasks", headers=H, json={"titulo": "x", "semana": "2026-W46", "responsable": "a@gmail.com"}).status_code == 422
    # campo extra / semana inválida
    assert c.post("/api/tasks", headers=H, json={"titulo": "x", "semana": "2026-W46", "eliminado": True}).status_code == 422
    assert c.get("/api/tasks?semana=2026-46").status_code == 400
    r = c.patch(f"/api/tasks/{t['id']}", headers=H, json={"estado": "doing", "orden": 500})
    assert r.json()["estado"] == "doing"
    c.post("/api/tasks", headers=H, json={"titulo": "Hecha", "semana": "2026-W46", "estado": "done"})
    r = c.post("/api/tasks/move-pending", headers=H, json={"desde": "2026-W46", "hacia": "2026-W47"})
    assert r.json()["movidas"] == 1
    assert len(c.get("/api/tasks?semana=2026-W47").json()) == 1
    assert c.delete(f"/api/tasks/{t['id']}", headers=H).status_code == 204
    assert c.get("/api/tasks?semana=2026-W47").json() == []
    assert c.delete(f"/api/tasks/{t['id']}", headers=H).status_code == 404
    r = c.get("/")
    assert r.status_code == 200 and "Content-Security-Policy" in r.headers
    assert c.get("/static/app.js").status_code == 200


def test_comentarios_orden_y_permisos():
    t = c.post("/api/tasks", headers=H, json={"titulo": "Con comentarios", "semana": "2026-W48"}).json()
    for txt in ("primero", "segundo", "tercero"):
        assert c.post(f"/api/tasks/{t['id']}/comments", headers=H, json={"texto": txt}).status_code == 201
    cs = c.get(f"/api/tasks/{t['id']}/comments").json()
    assert [x["texto"] for x in cs] == ["tercero", "segundo", "primero"]  # más nuevo arriba
    assert c.post(f"/api/tasks/{t['id']}/comments", headers=H, json={"texto": "   "}).status_code == 422
    assert c.get("/api/tasks?semana=2026-W48").json()[0]["comentarios"] == 3
    # otro autor no puede borrar
    import app.main as m
    m.storage._comments[t["id"]][cs[0]["id"]]["autor"] = "otro@banco.com"
    assert c.delete(f"/api/tasks/{t['id']}/comments/{cs[0]['id']}", headers=H).status_code == 403
    assert c.delete(f"/api/tasks/{t['id']}/comments/{cs[1]['id']}", headers=H).status_code == 204
    assert [x["texto"] for x in c.get(f"/api/tasks/{t['id']}/comments").json()] == ["tercero", "primero"]
    assert c.get("/api/tasks?semana=2026-W48").json()[0]["comentarios"] == 2


def test_columnas():
    cols = c.get("/api/columns").json()
    assert [x["id"] for x in cols] == ["todo", "doing", "done"]
    r = c.post("/api/columns", headers=H, json={"nombre": "Bloqueado", "color": "rojo"})
    assert r.status_code == 201, r.text
    bloq = r.json()["id"]
    assert c.post("/api/columns", headers=H, json={"nombre": "bloqueado"}).status_code == 409
    assert c.post("/api/columns", headers=H, json={"nombre": "X", "color": "fucsia"}).status_code == 422
    # reordenar: Bloqueado segunda
    r = c.put("/api/columns/order", headers=H, json={"ids": ["todo", bloq, "doing", "done"]})
    assert [x["id"] for x in r.json()] == ["todo", bloq, "doing", "done"]
    assert c.put("/api/columns/order", headers=H, json={"ids": ["todo", "doing"]}).status_code == 409
    # tarea en columna nueva; columna inexistente rechazada
    t = c.post("/api/tasks", headers=H, json={"titulo": "Esperando proveedor", "semana": "2026-W49", "estado": bloq}).json()
    assert c.post("/api/tasks", headers=H, json={"titulo": "x", "semana": "2026-W49", "estado": "nope"}).status_code == 400
    assert c.patch(f"/api/tasks/{t['id']}", headers=H, json={"estado": "nope"}).status_code == 400
    # no se puede borrar con tareas
    assert c.delete(f"/api/columns/{bloq}", headers=H).status_code == 409
    # renombrar y marcar final => no se mueve a la semana siguiente
    r = c.patch(f"/api/columns/{bloq}", headers=H, json={"nombre": "Cerrado por proveedor", "final": True})
    assert r.json()["final"] is True
    assert c.post("/api/tasks/move-pending", headers=H, json={"desde": "2026-W49", "hacia": "2026-W50"}).json()["movidas"] == 0
    c.patch(f"/api/tasks/{t['id']}", headers=H, json={"estado": "todo"})
    assert c.delete(f"/api/columns/{bloq}", headers=H).status_code == 204
    assert [x["id"] for x in c.get("/api/columns").json()] == ["todo", "doing", "done"]
