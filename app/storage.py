"""Capa de persistencia.

- FirestoreStorage: la que se usa en Cloud Run.
- MemoryStorage: solo para desarrollo local (USE_MEMORY_DB=1). No persiste nada.
"""
from __future__ import annotations

import os
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

COLLECTION = "tasks"
COLUMNS_COLLECTION = "columns"

# Columnas iniciales. Los ids coinciden con los estados originales del MVP.
DEFAULT_COLUMNS = [
    {"id": "todo", "nombre": "Por hacer", "color": "azul", "final": False, "orden": 1000},
    {"id": "doing", "nombre": "En curso", "color": "ambar", "final": False, "orden": 2000},
    {"id": "done", "nombre": "Hecho", "color": "verde", "final": True, "orden": 3000},
]


def now_iso() -> str:
    # Milisegundos: permite ordenar bien comentarios hechos en el mismo segundo.
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class FirestoreStorage:
    def __init__(self) -> None:
        from google.cloud import firestore  # import diferido: no hace falta en modo memoria
        from google.cloud.firestore_v1.base_query import FieldFilter

        self._firestore = firestore
        self._FieldFilter = FieldFilter
        self.db = firestore.Client(database=os.getenv("FIRESTORE_DATABASE", "(default)"))
        self.col = self.db.collection(COLLECTION)
        self.cols = self.db.collection(COLUMNS_COLLECTION)

    # --- Columnas ---
    def list_columns(self) -> list[dict[str, Any]]:
        out = []
        for doc in self.cols.stream():
            data = doc.to_dict() or {}
            if data.get("eliminado"):
                continue
            data["id"] = doc.id
            out.append(data)
        if not out and not self._any_column_doc():
            # Primera vez: crea las columnas por defecto (ids fijos => idempotente).
            batch = self.db.batch()
            for c in DEFAULT_COLUMNS:
                batch.set(self.cols.document(c["id"]), {k: v for k, v in c.items() if k != "id"})
            batch.commit()
            return [dict(c) for c in DEFAULT_COLUMNS]
        return sorted(out, key=lambda c: c.get("orden", 0))

    def _any_column_doc(self) -> bool:
        return any(True for _ in self.cols.limit(1).stream())

    def get_column(self, col_id: str) -> Optional[dict[str, Any]]:
        doc = self.cols.document(col_id).get()
        if not doc.exists:
            return None
        data = doc.to_dict() or {}
        if data.get("eliminado"):
            return None
        data["id"] = doc.id
        return data

    def create_column(self, data: dict[str, Any]) -> dict[str, Any]:
        ref = self.cols.document()
        ref.set(data)
        return {**data, "id": ref.id}

    def update_column(self, col_id: str, changes: dict[str, Any]) -> None:
        self.cols.document(col_id).update(changes)

    def reorder_columns(self, ids: list[str], changes: dict[str, Any]) -> None:
        batch = self.db.batch()
        for i, cid in enumerate(ids):
            batch.update(self.cols.document(cid), {**changes, "orden": (i + 1) * 1000})
        batch.commit()

    def column_has_tasks(self, col_id: str) -> bool:
        q = self.col.where(filter=self._FieldFilter("estado", "==", col_id))
        return any(not (d.to_dict() or {}).get("eliminado") for d in q.stream())

    def list_week(self, semana: str) -> list[dict[str, Any]]:
        # Solo filtro por igualdad en un campo: no requiere índice compuesto.
        query = self.col.where(filter=self._FieldFilter("semana", "==", semana))
        out = []
        for doc in query.stream():
            data = doc.to_dict() or {}
            if data.get("eliminado"):
                continue
            data["id"] = doc.id
            out.append(data)
        return out

    def get(self, task_id: str) -> Optional[dict[str, Any]]:
        doc = self.col.document(task_id).get()
        if not doc.exists:
            return None
        data = doc.to_dict() or {}
        if data.get("eliminado"):
            return None
        data["id"] = doc.id
        return data

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        ref = self.col.document()
        ref.set(data)
        return {**data, "id": ref.id}

    def update(self, task_id: str, changes: dict[str, Any]) -> Optional[dict[str, Any]]:
        ref = self.col.document(task_id)
        if self.get(task_id) is None:
            return None
        ref.update(changes)
        return self.get(task_id)

    # --- Comentarios: subcolección tasks/{id}/comments ---
    def _comments(self, task_id: str):
        return self.col.document(task_id).collection("comments")

    def list_comments(self, task_id: str) -> list[dict[str, Any]]:
        q = self._comments(task_id).order_by("creadoEn", direction=self._firestore.Query.DESCENDING)
        out = []
        for doc in q.stream():
            data = doc.to_dict() or {}
            if data.get("eliminado"):
                continue
            data["id"] = doc.id
            out.append(data)
        return out

    def add_comment(self, task_id: str, data: dict[str, Any]) -> dict[str, Any]:
        ref = self._comments(task_id).document()
        batch = self.db.batch()
        batch.set(ref, data)
        batch.update(self.col.document(task_id), {"comentarios": self._firestore.Increment(1)})
        batch.commit()
        return {**data, "id": ref.id}

    def get_comment(self, task_id: str, comment_id: str) -> Optional[dict[str, Any]]:
        doc = self._comments(task_id).document(comment_id).get()
        if not doc.exists:
            return None
        data = doc.to_dict() or {}
        if data.get("eliminado"):
            return None
        data["id"] = doc.id
        return data

    def delete_comment(self, task_id: str, comment_id: str, changes: dict[str, Any]) -> None:
        batch = self.db.batch()
        batch.update(self._comments(task_id).document(comment_id), {**changes, "eliminado": True})
        batch.update(self.col.document(task_id), {"comentarios": self._firestore.Increment(-1)})
        batch.commit()

    def move_pending(self, desde: str, hacia: str, changes: dict[str, Any], finales: set[str]) -> list[str]:
        pendientes = [t for t in self.list_week(desde) if t.get("estado") not in finales]
        moved: list[str] = []
        # Firestore admite hasta 500 escrituras por batch.
        for i in range(0, len(pendientes), 400):
            batch = self.db.batch()
            for t in pendientes[i : i + 400]:
                batch.update(self.col.document(t["id"]), {**changes, "semana": hacia})
                moved.append(t["id"])
            batch.commit()
        return moved


class MemoryStorage:
    """Almacenamiento en memoria para pruebas locales."""

    def __init__(self) -> None:
        self._data: dict[str, dict[str, Any]] = {}
        self._comments: dict[str, dict[str, dict[str, Any]]] = {}
        self._columns: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def list_comments(self, task_id: str) -> list[dict[str, Any]]:
        with self._lock:
            items = [{**v, "id": k} for k, v in self._comments.get(task_id, {}).items() if not v.get("eliminado")]
        return sorted(items, key=lambda c: c["creadoEn"], reverse=True)

    def add_comment(self, task_id: str, data: dict[str, Any]) -> dict[str, Any]:
        cid = uuid.uuid4().hex[:20]
        with self._lock:
            self._comments.setdefault(task_id, {})[cid] = dict(data)
            self._data[task_id]["comentarios"] = self._data[task_id].get("comentarios", 0) + 1
        return {**data, "id": cid}

    def get_comment(self, task_id: str, comment_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            v = self._comments.get(task_id, {}).get(comment_id)
            if v is None or v.get("eliminado"):
                return None
            return {**v, "id": comment_id}

    def delete_comment(self, task_id: str, comment_id: str, changes: dict[str, Any]) -> None:
        with self._lock:
            self._comments[task_id][comment_id].update({**changes, "eliminado": True})
            self._data[task_id]["comentarios"] = max(0, self._data[task_id].get("comentarios", 1) - 1)

    def list_week(self, semana: str) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {**v, "id": k}
                for k, v in self._data.items()
                if v.get("semana") == semana and not v.get("eliminado")
            ]

    def get(self, task_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            v = self._data.get(task_id)
            if v is None or v.get("eliminado"):
                return None
            return {**v, "id": task_id}

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        task_id = uuid.uuid4().hex[:20]
        with self._lock:
            self._data[task_id] = dict(data)
        return {**data, "id": task_id}

    def update(self, task_id: str, changes: dict[str, Any]) -> Optional[dict[str, Any]]:
        with self._lock:
            v = self._data.get(task_id)
            if v is None or v.get("eliminado"):
                return None
            v.update(changes)
        return self.get(task_id)

    # --- Columnas ---
    def list_columns(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self._columns:
                for c in DEFAULT_COLUMNS:
                    self._columns[c["id"]] = {k: v for k, v in c.items() if k != "id"}
            items = [{**v, "id": k} for k, v in self._columns.items() if not v.get("eliminado")]
        return sorted(items, key=lambda c: c.get("orden", 0))

    def get_column(self, col_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            v = self._columns.get(col_id)
            if v is None or v.get("eliminado"):
                return None
            return {**v, "id": col_id}

    def create_column(self, data: dict[str, Any]) -> dict[str, Any]:
        cid = uuid.uuid4().hex[:20]
        with self._lock:
            self._columns[cid] = dict(data)
        return {**data, "id": cid}

    def update_column(self, col_id: str, changes: dict[str, Any]) -> None:
        with self._lock:
            self._columns[col_id].update(changes)

    def reorder_columns(self, ids: list[str], changes: dict[str, Any]) -> None:
        with self._lock:
            for i, cid in enumerate(ids):
                self._columns[cid].update({**changes, "orden": (i + 1) * 1000})

    def column_has_tasks(self, col_id: str) -> bool:
        with self._lock:
            return any(v.get("estado") == col_id and not v.get("eliminado") for v in self._data.values())

    def move_pending(self, desde: str, hacia: str, changes: dict[str, Any], finales: set[str]) -> list[str]:
        moved = []
        with self._lock:
            for k, v in self._data.items():
                if v.get("semana") == desde and v.get("estado") not in finales and not v.get("eliminado"):
                    v.update({**changes, "semana": hacia})
                    moved.append(k)
        return moved


def build_storage():
    if os.getenv("USE_MEMORY_DB") == "1":
        if os.getenv("K_SERVICE"):
            raise RuntimeError("USE_MEMORY_DB no está permitido en Cloud Run")
        return MemoryStorage()
    return FirestoreStorage()
