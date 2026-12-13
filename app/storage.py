"""Capa de persistencia local con SQLite (y memoria para tests).

- SQLiteStorage: base de datos local persistente en archivo SQLite (por defecto data/kanban.db)
  y archivos adjuntos en la carpeta hermana `attachments/`.
- MemoryStorage: almacenamiento en memoria para pruebas rápidas (USE_MEMORY_DB=1).
"""
from __future__ import annotations

import os
import secrets
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

# Columnas iniciales. Los ids coinciden con los estados originales del MVP.
DEFAULT_COLUMNS = [
    {"id": "todo", "nombre": "Por hacer", "color": "azul", "final": False, "orden": 1000},
    {"id": "doing", "nombre": "En curso", "color": "ambar", "final": False, "orden": 2000},
    {"id": "done", "nombre": "Hecho", "color": "verde", "final": True, "orden": 3000},
]

DEFAULT_SQLITE_PATH = Path(__file__).resolve().parent.parent / "data" / "kanban.db"

TASK_COLUMNS = (
    "id", "titulo", "descripcion", "estado", "semana", "responsable",
    "prioridad", "orden", "comentarios", "adjuntos", "creadoPor", "creadoEn",
    "modificadoPor", "modificadoEn", "eliminado", "eliminadoPor", "eliminadoEn",
)
COL_COLUMNS = (
    "id", "nombre", "color", "final", "orden", "creadoPor", "creadoEn",
    "modificadoPor", "modificadoEn", "eliminado", "eliminadoPor", "eliminadoEn",
)
COMMENT_COLUMNS = (
    "id", "task_id", "autor", "texto", "creadoEn",
    "eliminado", "eliminadoPor", "eliminadoEn",
)


def now_iso() -> str:
    # Milisegundos: permite ordenar bien comentarios hechos en el mismo segundo.
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _row_to_task(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["eliminado"] = bool(d.get("eliminado"))
    d["comentarios"] = int(d.get("comentarios") or 0)
    d["adjuntos"] = int(d.get("adjuntos") or 0)
    return d


def _row_to_column(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["final"] = bool(d.get("final"))
    d["eliminado"] = bool(d.get("eliminado"))
    return d


def _row_to_comment(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["eliminado"] = bool(d.get("eliminado"))
    return d


def _row_to_attachment(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["eliminado"] = bool(d.get("eliminado"))
    d["tamano"] = int(d.get("tamano") or 0)
    return d


class SQLiteStorage:
    """Almacenamiento persistente en SQLite (thread-safe, modo WAL) + adjuntos en disco."""

    def __init__(self, db_path: Optional[str | Path] = None) -> None:
        raw_path = db_path or os.getenv("SQLITE_PATH", "").strip() or DEFAULT_SQLITE_PATH
        self.db_path = Path(raw_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.attachments_dir = self.db_path.parent / "attachments"
        self.attachments_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS app_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS columns (
                    id TEXT PRIMARY KEY,
                    nombre TEXT NOT NULL,
                    color TEXT NOT NULL DEFAULT 'gris',
                    final INTEGER NOT NULL DEFAULT 0,
                    orden INTEGER NOT NULL DEFAULT 0,
                    creadoPor TEXT,
                    creadoEn TEXT,
                    modificadoPor TEXT,
                    modificadoEn TEXT,
                    eliminado INTEGER NOT NULL DEFAULT 0,
                    eliminadoPor TEXT,
                    eliminadoEn TEXT
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    titulo TEXT NOT NULL,
                    descripcion TEXT NOT NULL DEFAULT '',
                    estado TEXT NOT NULL,
                    semana TEXT NOT NULL,
                    responsable TEXT NOT NULL DEFAULT '',
                    prioridad TEXT NOT NULL DEFAULT 'media',
                    orden REAL NOT NULL DEFAULT 0,
                    comentarios INTEGER NOT NULL DEFAULT 0,
                    adjuntos INTEGER NOT NULL DEFAULT 0,
                    creadoPor TEXT,
                    creadoEn TEXT,
                    modificadoPor TEXT,
                    modificadoEn TEXT,
                    eliminado INTEGER NOT NULL DEFAULT 0,
                    eliminadoPor TEXT,
                    eliminadoEn TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_tasks_semana ON tasks(semana);
                CREATE INDEX IF NOT EXISTS idx_tasks_estado ON tasks(estado);

                CREATE TABLE IF NOT EXISTS comments (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    autor TEXT NOT NULL,
                    texto TEXT NOT NULL,
                    creadoEn TEXT NOT NULL,
                    eliminado INTEGER NOT NULL DEFAULT 0,
                    eliminadoPor TEXT,
                    eliminadoEn TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_comments_task ON comments(task_id, creadoEn DESC);

                CREATE TABLE IF NOT EXISTS attachments (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    comment_id TEXT,
                    nombre TEXT NOT NULL,
                    content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
                    tamano INTEGER NOT NULL DEFAULT 0,
                    autor TEXT NOT NULL,
                    creadoEn TEXT NOT NULL,
                    eliminado INTEGER NOT NULL DEFAULT 0,
                    eliminadoPor TEXT,
                    eliminadoEn TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_attachments_task ON attachments(task_id, comment_id);
                """
            )
            # Migración automática si la tabla tasks ya existía sin la columna adjuntos.
            task_cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(tasks)").fetchall()}
            if "adjuntos" not in task_cols:
                self._conn.execute("ALTER TABLE tasks ADD COLUMN adjuntos INTEGER NOT NULL DEFAULT 0")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- Usuarios y metadatos ---------------------------------------------------
    def get_or_create_secret(self, key: str = "session_secret") -> str:
        with self._lock, self._conn:
            row = self._conn.execute("SELECT value FROM app_meta WHERE key = ?", (key,)).fetchone()
            if row:
                return str(row["value"])
            val = secrets.token_hex(32)
            self._conn.execute("INSERT INTO app_meta (key, value) VALUES (?, ?)", (key, val))
            return val

    def has_users(self) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
            return row is not None

    def get_user(self, username: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT username, display_name, password_hash, created_at FROM users WHERE username = ?",
                (username,),
            ).fetchone()
            return dict(row) if row else None

    def create_initial_user(
        self, username: str, password_hash: str, created_at: str, display_name: Optional[str] = None
    ) -> Optional[dict[str, Any]]:
        """Crea el primer usuario solo si la tabla de usuarios está vacía (operación atómica)."""
        disp = (display_name or username).strip() or username
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            try:
                exists = cur.execute("SELECT 1 FROM users LIMIT 1").fetchone()
                if exists is not None:
                    self._conn.rollback()
                    return None
                cur.execute(
                    "INSERT INTO users (username, display_name, password_hash, created_at) VALUES (?, ?, ?, ?)",
                    (username, disp, password_hash, created_at),
                )
                self._conn.commit()
                return {
                    "username": username,
                    "display_name": disp,
                    "password_hash": password_hash,
                    "created_at": created_at,
                }
            except Exception:
                self._conn.rollback()
                raise

    # --- Columnas ---------------------------------------------------------------
    def list_columns(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM columns WHERE eliminado = 0 ORDER BY orden ASC"
            ).fetchall()
            if not rows:
                any_col = self._conn.execute("SELECT 1 FROM columns LIMIT 1").fetchone()
                if any_col is None:
                    with self._conn:
                        for c in DEFAULT_COLUMNS:
                            self._conn.execute(
                                "INSERT INTO columns (id, nombre, color, final, orden, eliminado) VALUES (?, ?, ?, ?, ?, 0)",
                                (c["id"], c["nombre"], c["color"], int(bool(c["final"])), c["orden"]),
                            )
                    return [dict(c) for c in DEFAULT_COLUMNS]
            return [_row_to_column(r) for r in rows]

    def get_column(self, col_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM columns WHERE id = ? AND eliminado = 0", (col_id,)
            ).fetchone()
            return _row_to_column(row) if row else None

    def create_column(self, data: dict[str, Any]) -> dict[str, Any]:
        cid = uuid.uuid4().hex[:20]
        record = {
            "id": cid,
            "nombre": data["nombre"],
            "color": data.get("color", "gris"),
            "final": int(bool(data.get("final", False))),
            "orden": int(data.get("orden", 0)),
            "creadoPor": data.get("creadoPor"),
            "creadoEn": data.get("creadoEn"),
            "modificadoPor": data.get("modificadoPor"),
            "modificadoEn": data.get("modificadoEn"),
            "eliminado": int(bool(data.get("eliminado", False))),
            "eliminadoPor": data.get("eliminadoPor"),
            "eliminadoEn": data.get("eliminadoEn"),
        }
        cols = ", ".join(record.keys())
        placeholders = ", ".join("?" for _ in record)
        with self._lock, self._conn:
            self._conn.execute(f"INSERT INTO columns ({cols}) VALUES ({placeholders})", tuple(record.values()))
        return {**data, "id": cid}

    def update_column(self, col_id: str, changes: dict[str, Any]) -> None:
        allowed = {k: v for k, v in changes.items() if k in COL_COLUMNS and k != "id"}
        if not allowed:
            return
        for bool_key in ("final", "eliminado"):
            if bool_key in allowed:
                allowed[bool_key] = int(bool(allowed[bool_key]))
        assignments = ", ".join(f"{k} = ?" for k in allowed)
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE columns SET {assignments} WHERE id = ?", (*allowed.values(), col_id))

    def reorder_columns(self, ids: list[str], changes: dict[str, Any]) -> None:
        mod_por = changes.get("modificadoPor")
        mod_en = changes.get("modificadoEn")
        with self._lock, self._conn:
            for i, cid in enumerate(ids):
                self._conn.execute(
                    "UPDATE columns SET orden = ?, modificadoPor = ?, modificadoEn = ? WHERE id = ?",
                    ((i + 1) * 1000, mod_por, mod_en, cid),
                )

    def column_has_tasks(self, col_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM tasks WHERE estado = ? AND eliminado = 0 LIMIT 1", (col_id,)
            ).fetchone()
            return row is not None

    # --- Tareas -----------------------------------------------------------------
    def list_week(self, semana: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tasks WHERE semana = ? AND eliminado = 0", (semana,)
            ).fetchall()
            return [_row_to_task(r) for r in rows]

    def get(self, task_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND eliminado = 0", (task_id,)
            ).fetchone()
            return _row_to_task(row) if row else None

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        task_id = uuid.uuid4().hex[:20]
        record = {
            "id": task_id,
            "titulo": data["titulo"],
            "descripcion": data.get("descripcion", ""),
            "estado": data.get("estado", "todo"),
            "semana": data["semana"],
            "responsable": data.get("responsable", ""),
            "prioridad": data.get("prioridad", "media"),
            "orden": float(data.get("orden", 0)),
            "comentarios": int(data.get("comentarios", 0)),
            "adjuntos": int(data.get("adjuntos", 0)),
            "creadoPor": data.get("creadoPor"),
            "creadoEn": data.get("creadoEn"),
            "modificadoPor": data.get("modificadoPor"),
            "modificadoEn": data.get("modificadoEn"),
            "eliminado": int(bool(data.get("eliminado", False))),
            "eliminadoPor": data.get("eliminadoPor"),
            "eliminadoEn": data.get("eliminadoEn"),
        }
        cols = ", ".join(record.keys())
        placeholders = ", ".join("?" for _ in record)
        with self._lock, self._conn:
            self._conn.execute(f"INSERT INTO tasks ({cols}) VALUES ({placeholders})", tuple(record.values()))
        return {**data, "comentarios": record["comentarios"], "adjuntos": record["adjuntos"], "id": task_id}

    def update(self, task_id: str, changes: dict[str, Any]) -> Optional[dict[str, Any]]:
        with self._lock:
            if self.get(task_id) is None:
                return None
            is_deleting = bool(changes.get("eliminado"))
            allowed = {k: v for k, v in changes.items() if k in TASK_COLUMNS and k != "id"}
            if "eliminado" in allowed:
                allowed["eliminado"] = int(bool(allowed["eliminado"]))
            att_ids_to_unlink: list[str] = []
            if allowed:
                assignments = ", ".join(f"{k} = ?" for k in allowed)
                with self._conn:
                    self._conn.execute(
                        f"UPDATE tasks SET {assignments} WHERE id = ?", (*allowed.values(), task_id)
                    )
                    if is_deleting:
                        rows = self._conn.execute(
                            "SELECT id FROM attachments WHERE task_id = ? AND eliminado = 0", (task_id,)
                        ).fetchall()
                        att_ids_to_unlink = [str(r["id"]) for r in rows]
                        if att_ids_to_unlink:
                            self._conn.execute(
                                "UPDATE attachments SET eliminado = 1, eliminadoPor = ?, eliminadoEn = ? WHERE task_id = ? AND eliminado = 0",
                                (changes.get("eliminadoPor"), changes.get("eliminadoEn"), task_id),
                            )
            for aid in att_ids_to_unlink:
                (self.attachments_dir / aid).unlink(missing_ok=True)
            return self.get(task_id)

    def move_pending(self, desde: str, hacia: str, changes: dict[str, Any], finales: set[str]) -> list[str]:
        mod_por = changes.get("modificadoPor")
        mod_en = changes.get("modificadoEn")
        with self._lock, self._conn:
            pendientes = [t for t in self.list_week(desde) if t.get("estado") not in finales]
            moved = [t["id"] for t in pendientes]
            for tid in moved:
                self._conn.execute(
                    "UPDATE tasks SET semana = ?, modificadoPor = ?, modificadoEn = ? WHERE id = ?",
                    (hacia, mod_por, mod_en, tid),
                )
            return moved

    # --- Comentarios ------------------------------------------------------------
    def list_comments(self, task_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM comments WHERE task_id = ? AND eliminado = 0 ORDER BY creadoEn DESC",
                (task_id,),
            ).fetchall()
            att_rows = self._conn.execute(
                "SELECT * FROM attachments WHERE task_id = ? AND comment_id IS NOT NULL AND eliminado = 0 ORDER BY creadoEn ASC",
                (task_id,),
            ).fetchall()
            by_comment: dict[str, list[dict[str, Any]]] = {}
            for ar in att_rows:
                a = _row_to_attachment(ar)
                by_comment.setdefault(str(a["comment_id"]), []).append(a)
            out = []
            for r in rows:
                c = _row_to_comment(r)
                c["adjuntos"] = by_comment.get(c["id"], [])
                out.append(c)
            return out

    def add_comment(self, task_id: str, data: dict[str, Any]) -> dict[str, Any]:
        cid = uuid.uuid4().hex[:20]
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO comments (id, task_id, autor, texto, creadoEn, eliminado)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    task_id,
                    data["autor"],
                    data["texto"],
                    data["creadoEn"],
                    int(bool(data.get("eliminado", False))),
                ),
            )
            self._conn.execute(
                "UPDATE tasks SET comentarios = COALESCE(comentarios, 0) + 1 WHERE id = ?",
                (task_id,),
            )
        return {**data, "id": cid, "adjuntos": []}

    def get_comment(self, task_id: str, comment_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM comments WHERE id = ? AND task_id = ? AND eliminado = 0",
                (comment_id, task_id),
            ).fetchone()
            return _row_to_comment(row) if row else None

    def delete_comment(self, task_id: str, comment_id: str, changes: dict[str, Any]) -> None:
        att_ids: list[str] = []
        with self._lock, self._conn:
            rows = self._conn.execute(
                "SELECT id FROM attachments WHERE task_id = ? AND comment_id = ? AND eliminado = 0",
                (task_id, comment_id),
            ).fetchall()
            att_ids = [str(r["id"]) for r in rows]
            if att_ids:
                self._conn.execute(
                    "UPDATE attachments SET eliminado = 1, eliminadoPor = ?, eliminadoEn = ? WHERE task_id = ? AND comment_id = ? AND eliminado = 0",
                    (changes.get("eliminadoPor"), changes.get("eliminadoEn"), task_id, comment_id),
                )
            self._conn.execute(
                "UPDATE comments SET eliminado = 1, eliminadoPor = ?, eliminadoEn = ? WHERE id = ? AND task_id = ?",
                (changes.get("eliminadoPor"), changes.get("eliminadoEn"), comment_id, task_id),
            )
            self._conn.execute(
                "UPDATE tasks SET comentarios = MAX(0, COALESCE(comentarios, 1) - 1), adjuntos = MAX(0, COALESCE(adjuntos, 0) - ?) WHERE id = ?",
                (len(att_ids), task_id),
            )
        for aid in att_ids:
            (self.attachments_dir / aid).unlink(missing_ok=True)

    # --- Archivos adjuntos ------------------------------------------------------
    def list_task_attachments(self, task_id: str) -> list[dict[str, Any]]:
        """Adjuntos asociados directamente a la descripción de la tarea (comment_id IS NULL)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM attachments WHERE task_id = ? AND comment_id IS NULL AND eliminado = 0 ORDER BY creadoEn ASC",
                (task_id,),
            ).fetchall()
            return [_row_to_attachment(r) for r in rows]

    def add_attachment(self, task_id: str, data: dict[str, Any], content: bytes) -> dict[str, Any]:
        att_id = uuid.uuid4().hex[:20]
        file_path = self.attachments_dir / att_id
        tamano = len(content)
        with self._lock:
            file_path.write_bytes(content)
            try:
                with self._conn:
                    self._conn.execute(
                        """
                        INSERT INTO attachments (id, task_id, comment_id, nombre, content_type, tamano, autor, creadoEn, eliminado)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                        """,
                        (
                            att_id,
                            task_id,
                            data.get("comment_id"),
                            data["nombre"],
                            data.get("content_type", "application/octet-stream"),
                            tamano,
                            data["autor"],
                            data["creadoEn"],
                        ),
                    )
                    self._conn.execute(
                        "UPDATE tasks SET adjuntos = COALESCE(adjuntos, 0) + 1 WHERE id = ?",
                        (task_id,),
                    )
            except Exception:
                file_path.unlink(missing_ok=True)
                raise
        return {
            **data,
            "id": att_id,
            "task_id": task_id,
            "tamano": tamano,
            "eliminado": False,
        }

    def get_attachment(self, task_id: str, att_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM attachments WHERE id = ? AND task_id = ? AND eliminado = 0",
                (att_id, task_id),
            ).fetchone()
            if not row:
                return None
            att = _row_to_attachment(row)
            if att.get("comment_id"):
                c = self.get_comment(task_id, str(att["comment_id"]))
                if c is None:
                    return None
            return att

    def get_attachment_source(self, task_id: str, att_id: str) -> Optional[Path | bytes]:
        with self._lock:
            if self.get_attachment(task_id, att_id) is None:
                return None
            file_path = self.attachments_dir / att_id
            return file_path if file_path.is_file() else None

    def delete_attachment(self, task_id: str, att_id: str, changes: dict[str, Any]) -> bool:
        with self._lock:
            if self.get_attachment(task_id, att_id) is None:
                return False
            with self._conn:
                self._conn.execute(
                    "UPDATE attachments SET eliminado = 1, eliminadoPor = ?, eliminadoEn = ? WHERE id = ? AND task_id = ?",
                    (changes.get("eliminadoPor"), changes.get("eliminadoEn"), att_id, task_id),
                )
                self._conn.execute(
                    "UPDATE tasks SET adjuntos = MAX(0, COALESCE(adjuntos, 1) - 1) WHERE id = ?",
                    (task_id,),
                )
            (self.attachments_dir / att_id).unlink(missing_ok=True)
            return True


class MemoryStorage:
    """Almacenamiento en memoria para pruebas automatizadas."""

    def __init__(self) -> None:
        self._data: dict[str, dict[str, Any]] = {}
        self._comments: dict[str, dict[str, dict[str, Any]]] = {}
        self._attachments: dict[str, dict[str, dict[str, Any]]] = {}
        self._blobs: dict[str, bytes] = {}
        self._columns: dict[str, dict[str, Any]] = {}
        self._users: dict[str, dict[str, Any]] = {}
        self._meta: dict[str, str] = {}
        self._lock = threading.RLock()

    def close(self) -> None:
        pass

    def get_or_create_secret(self, key: str = "session_secret") -> str:
        with self._lock:
            if key not in self._meta:
                self._meta[key] = secrets.token_hex(32)
            return self._meta[key]

    def has_users(self) -> bool:
        with self._lock:
            return bool(self._users)

    def get_user(self, username: str) -> Optional[dict[str, Any]]:
        with self._lock:
            u = self._users.get(username)
            return dict(u) if u else None

    def create_initial_user(
        self, username: str, password_hash: str, created_at: str, display_name: Optional[str] = None
    ) -> Optional[dict[str, Any]]:
        disp = (display_name or username).strip() or username
        with self._lock:
            if self._users:
                return None
            user = {
                "username": username,
                "display_name": disp,
                "password_hash": password_hash,
                "created_at": created_at,
            }
            self._users[username] = user
            return dict(user)

    def list_comments(self, task_id: str) -> list[dict[str, Any]]:
        with self._lock:
            atts = self._attachments.get(task_id, {})
            by_comment: dict[str, list[dict[str, Any]]] = {}
            for aid, av in atts.items():
                if not av.get("eliminado") and av.get("comment_id"):
                    by_comment.setdefault(str(av["comment_id"]), []).append({**av, "id": aid})
            for lst in by_comment.values():
                lst.sort(key=lambda a: a["creadoEn"])
            items = [
                {**v, "id": k, "adjuntos": by_comment.get(k, [])}
                for k, v in self._comments.get(task_id, {}).items()
                if not v.get("eliminado")
            ]
        return sorted(items, key=lambda c: c["creadoEn"], reverse=True)

    def add_comment(self, task_id: str, data: dict[str, Any]) -> dict[str, Any]:
        cid = uuid.uuid4().hex[:20]
        with self._lock:
            self._comments.setdefault(task_id, {})[cid] = dict(data)
            self._data[task_id]["comentarios"] = self._data[task_id].get("comentarios", 0) + 1
        return {**data, "id": cid, "adjuntos": []}

    def get_comment(self, task_id: str, comment_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            v = self._comments.get(task_id, {}).get(comment_id)
            if v is None or v.get("eliminado"):
                return None
            return {**v, "id": comment_id}

    def delete_comment(self, task_id: str, comment_id: str, changes: dict[str, Any]) -> None:
        with self._lock:
            removed = 0
            for aid, av in self._attachments.get(task_id, {}).items():
                if av.get("comment_id") == comment_id and not av.get("eliminado"):
                    av.update({**changes, "eliminado": True})
                    self._blobs.pop(aid, None)
                    removed += 1
            self._comments[task_id][comment_id].update({**changes, "eliminado": True})
            self._data[task_id]["comentarios"] = max(0, self._data[task_id].get("comentarios", 1) - 1)
            self._data[task_id]["adjuntos"] = max(0, self._data[task_id].get("adjuntos", 0) - removed)

    def list_task_attachments(self, task_id: str) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                {**v, "id": k}
                for k, v in self._attachments.get(task_id, {}).items()
                if not v.get("eliminado") and not v.get("comment_id")
            ]
        return sorted(items, key=lambda a: a["creadoEn"])

    def add_attachment(self, task_id: str, data: dict[str, Any], content: bytes) -> dict[str, Any]:
        att_id = uuid.uuid4().hex[:20]
        tamano = len(content)
        rec = {**data, "task_id": task_id, "tamano": tamano, "eliminado": False}
        with self._lock:
            self._attachments.setdefault(task_id, {})[att_id] = rec
            self._blobs[att_id] = content
            self._data[task_id]["adjuntos"] = self._data[task_id].get("adjuntos", 0) + 1
        return {**rec, "id": att_id}

    def get_attachment(self, task_id: str, att_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            v = self._attachments.get(task_id, {}).get(att_id)
            if v is None or v.get("eliminado"):
                return None
            if v.get("comment_id") and self.get_comment(task_id, str(v["comment_id"])) is None:
                return None
            return {**v, "id": att_id}

    def get_attachment_source(self, task_id: str, att_id: str) -> Optional[Path | bytes]:
        with self._lock:
            if self.get_attachment(task_id, att_id) is None:
                return None
            return self._blobs.get(att_id)

    def delete_attachment(self, task_id: str, att_id: str, changes: dict[str, Any]) -> bool:
        with self._lock:
            if self.get_attachment(task_id, att_id) is None:
                return False
            self._attachments[task_id][att_id].update({**changes, "eliminado": True})
            self._blobs.pop(att_id, None)
            self._data[task_id]["adjuntos"] = max(0, self._data[task_id].get("adjuntos", 1) - 1)
            return True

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
            if changes.get("eliminado"):
                for aid, av in self._attachments.get(task_id, {}).items():
                    av["eliminado"] = True
                    self._blobs.pop(aid, None)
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
        return MemoryStorage()
    return SQLiteStorage()
