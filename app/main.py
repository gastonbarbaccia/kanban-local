"""Kanban semanal - API + frontend estático (ejecución local con SQLite).

El primer inicio de sesión registra el usuario y la contraseña en SQLite (ver app/auth.py).
La sesión autenticada vive en una cookie firmada.
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import sys
from pathlib import Path
from typing import Annotated, Any, Literal, Optional
from urllib.parse import quote, unquote

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .auth import Auth, AuthSettings, install_auth_handlers
from .directory import Directory
from .storage import build_storage, now_iso

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------
AUTH_SETTINGS = AuthSettings.from_env()
AUTH_SETTINGS.validate()
ALLOWED_DOMAIN = AUTH_SETTINGS.allowed_domain
CSRF_HEADER_VALUE = "kanban-semanal"
MAX_UPLOAD_MB = float(os.getenv("MAX_UPLOAD_MB", "25"))
MAX_UPLOAD_BYTES = int(MAX_UPLOAD_MB * 1024 * 1024)

SAFE_INLINE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})

WEEK_PATTERN = r"^\d{4}-W(0[1-9]|[1-4]\d|5[0-3])$"
EMAIL_RE = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}$")
CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
ID_RE = re.compile(r"^[A-Za-z0-9]{1,40}$")

STATIC_DIR = Path(__file__).parent / "static"
# Las imágenes slim de Docker no traen /etc/mime.types; con nosniff el tipo tiene que ser correcto.
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("image/svg+xml", ".svg")

storage = build_storage()
app = FastAPI(title="Kanban semanal", docs_url=None, redoc_url=None, openapi_url=None)


# ---------------------------------------------------------------------------
# Logging estructurado
# ---------------------------------------------------------------------------
def log(severity: str, message: str, **fields: Any) -> None:
    print(json.dumps({"severity": severity, "message": message, **fields}, ensure_ascii=False), file=sys.stdout, flush=True)


def audit(user: str, action: str, task_id: Optional[str] = None, **details: Any) -> None:
    log("NOTICE", f"audit {action}", audit={"user": user, "action": action, "task_id": task_id, **details})


# ---------------------------------------------------------------------------
# Identidad local
# ---------------------------------------------------------------------------
auth = Auth(AUTH_SETTINGS, storage, log)
current_user = auth.current_user
directory = Directory(AUTH_SETTINGS, log)


def check_responsable(email: Optional[str], actual: Optional[str] = None) -> None:
    """Si hay un directorio configurado, valida que el responsable pertenezca a él."""
    if not email or email == actual:
        return
    known = directory.lookup()
    if known is not None and email not in known:
        raise HTTPException(400, "El responsable tiene que ser miembro del directorio del tablero")


# ---------------------------------------------------------------------------
# Middleware: CSRF simple + headers de seguridad
# ---------------------------------------------------------------------------
@app.middleware("http")
async def security_middleware(request: Request, call_next):
    if request.method in ("POST", "PATCH", "PUT", "DELETE"):
        if request.headers.get("x-requested-with") != CSRF_HEADER_VALUE:
            return JSONResponse({"detail": "Solicitud rechazada"}, status_code=403)
    response = await call_next(request)
    if "Content-Security-Policy" not in response.headers:
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
        )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if AUTH_SETTINGS.public_url.startswith("https://"):
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if request.url.path.startswith(("/api/", "/auth/")) and "Cache-Control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


# La sesión va por fuera del middleware de seguridad: se agrega después, así queda más externa.
install_auth_handlers(app, auth)
app.include_router(auth.router)


# ---------------------------------------------------------------------------
# Modelos
# ---------------------------------------------------------------------------
# El estado de una tarea es el id de la columna donde está.
Estado = Annotated[str, Field(pattern=r"^[A-Za-z0-9]{1,40}$")]
Color = Literal["azul", "celeste", "verde", "ambar", "naranja", "rojo", "rosa", "violeta", "gris"]
MAX_COLUMNS = 12
Prioridad = Literal["alta", "media", "baja"]


def _validate_responsable(v: Optional[str]) -> Optional[str]:
    if v is None:
        return v
    v = v.strip().lower()
    if v == "":
        return v
    if CONTROL_CHARS_RE.search(v):
        raise ValueError("responsable inválido")
    if ALLOWED_DOMAIN:
        if not EMAIL_RE.match(v):
            raise ValueError("email inválido")
        if not v.endswith("@" + ALLOWED_DOMAIN):
            raise ValueError(f"el responsable debe ser @{ALLOWED_DOMAIN}")
    return v


class TaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    titulo: str = Field(min_length=1, max_length=200)
    descripcion: str = Field(default="", max_length=5000)
    estado: Estado = "todo"
    semana: str = Field(pattern=WEEK_PATTERN)
    responsable: str = Field(default="", max_length=254)
    prioridad: Prioridad = "media"
    orden: float = Field(default=0, allow_inf_nan=False)

    @field_validator("titulo")
    @classmethod
    def _titulo(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("el título no puede estar vacío")
        return v

    @field_validator("responsable")
    @classmethod
    def _resp(cls, v: str) -> str:
        return _validate_responsable(v) or ""


class TaskUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    titulo: Optional[str] = Field(default=None, min_length=1, max_length=200)
    descripcion: Optional[str] = Field(default=None, max_length=5000)
    estado: Optional[Estado] = None
    semana: Optional[str] = Field(default=None, pattern=WEEK_PATTERN)
    responsable: Optional[str] = Field(default=None, max_length=254)
    prioridad: Optional[Prioridad] = None
    orden: Optional[float] = Field(default=None, allow_inf_nan=False)

    @field_validator("titulo")
    @classmethod
    def _titulo(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("el título no puede estar vacío")
        return v

    @field_validator("responsable")
    @classmethod
    def _resp(cls, v: Optional[str]) -> Optional[str]:
        return _validate_responsable(v)


class MovePending(BaseModel):
    model_config = ConfigDict(extra="forbid")
    desde: str = Field(pattern=WEEK_PATTERN)
    hacia: str = Field(pattern=WEEK_PATTERN)


class CommentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    texto: str = Field(default="", max_length=3000)
    conAdjuntos: bool = False

    @model_validator(mode="after")
    def _validate_comment(self) -> "CommentCreate":
        self.texto = self.texto.strip()
        if not self.texto and not self.conAdjuntos:
            raise ValueError("el comentario no puede estar vacío")
        return self


PUBLIC_FIELDS = (
    "id", "titulo", "descripcion", "estado", "semana", "responsable", "prioridad", "orden",
    "comentarios", "adjuntos", "creadoPor", "creadoEn", "modificadoPor", "modificadoEn",
)
COMMENT_FIELDS = ("id", "autor", "texto", "creadoEn")
COLUMN_FIELDS = ("id", "nombre", "color", "final", "orden")


class ColumnCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nombre: str = Field(min_length=1, max_length=40)
    color: Color = "gris"
    final: bool = False

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("el nombre no puede estar vacío")
        return v


class ColumnUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nombre: Optional[str] = Field(default=None, min_length=1, max_length=40)
    color: Optional[Color] = None
    final: Optional[bool] = None

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("el nombre no puede estar vacío")
        return v


class ColumnOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9]{1,40}$")]] = Field(min_length=1, max_length=MAX_COLUMNS)


def public_column(c: dict[str, Any]) -> dict[str, Any]:
    return {k: c.get(k) for k in COLUMN_FIELDS}


def check_column(col_id: str) -> None:
    # list_columns crea las columnas por defecto si la base está vacía.
    if col_id not in {c["id"] for c in storage.list_columns()}:
        raise HTTPException(400, "La columna indicada no existe")


def public(task: dict[str, Any]) -> dict[str, Any]:
    out = {k: task.get(k) for k in PUBLIC_FIELDS}
    out["comentarios"] = out["comentarios"] or 0
    out["adjuntos"] = out["adjuntos"] or 0
    return out


def public_attachment(att: dict[str, Any]) -> dict[str, Any]:
    ctype = (att.get("content_type") or "application/octet-stream").split(";", 1)[0].strip().lower()
    return {
        "id": att.get("id"),
        "nombre": att.get("nombre") or "adjunto",
        "contentType": ctype,
        "tamano": int(att.get("tamano") or 0),
        "autor": att.get("autor"),
        "creadoEn": att.get("creadoEn"),
        "commentId": att.get("comment_id"),
        "esImagen": ctype in SAFE_INLINE_TYPES,
    }


def public_comment(comment: dict[str, Any]) -> dict[str, Any]:
    out = {k: comment.get(k) for k in COMMENT_FIELDS}
    out["adjuntos"] = [public_attachment(a) for a in (comment.get("adjuntos") or [])]
    return out


def check_id(task_id: str) -> None:
    if not ID_RE.match(task_id):
        raise HTTPException(400, "id inválido")


def _sanitize_filename(raw: Optional[str]) -> str:
    decoded = unquote(raw or "").strip()
    decoded = decoded.replace("\\", "/").split("/")[-1]
    decoded = CONTROL_CHARS_RE.sub("", decoded).strip()
    if not decoded or decoded in (".", ".."):
        return "adjunto"
    return decoded[:200]


async def _read_upload(request: Request) -> tuple[str, str, bytes]:
    filename = _sanitize_filename(request.headers.get("x-filename"))
    raw_ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if not raw_ctype or raw_ctype == "application/octet-stream":
        guessed, _ = mimetypes.guess_type(filename)
        if guessed:
            raw_ctype = guessed.lower()
    content_type = raw_ctype or "application/octet-stream"

    buf = bytearray()
    async for chunk in request.stream():
        buf.extend(chunk)
        if len(buf) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, f"El archivo supera el tamaño máximo permitido ({int(MAX_UPLOAD_MB)} MB)")
    if not buf:
        raise HTTPException(400, "El archivo está vacío")
    return filename, content_type, bytes(buf)


def _content_disposition(disposition: str, filename: str) -> str:
    ascii_name = re.sub(r'[^\x20-\x7e]|["\\;]', "_", filename) or "adjunto"
    utf8_name = quote(filename, safe="")
    return f'{disposition}; filename="{ascii_name}"; filename*=UTF-8\'\'{utf8_name}'


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
@app.get("/api/me")
def me(request: Request, user: str = Depends(current_user)):
    return {"email": user, "dominio": ALLOWED_DOMAIN or None, "maxUploadMb": MAX_UPLOAD_MB, **auth.profile(request)}


@app.get("/api/people")
def list_people(user: str = Depends(current_user)):
    """Personas sugeridas para asignar como responsables."""
    people = directory.people()
    return {"disponible": people is not None, "personas": people or []}


@app.get("/api/tasks")
def list_tasks(semana: str, user: str = Depends(current_user)):
    if not re.match(WEEK_PATTERN, semana):
        raise HTTPException(400, "semana inválida (formato AAAA-Wnn)")
    tasks = sorted(storage.list_week(semana), key=lambda t: (t.get("orden") or 0, t.get("creadoEn") or ""))
    return [public(t) for t in tasks]


@app.post("/api/tasks", status_code=201)
def create_task(body: TaskCreate, user: str = Depends(current_user)):
    check_column(body.estado)
    check_responsable(body.responsable)
    ts = now_iso()
    data = {
        **body.model_dump(),
        "creadoPor": user, "creadoEn": ts,
        "modificadoPor": user, "modificadoEn": ts,
        "eliminado": False,
    }
    task = storage.create(data)
    audit(user, "create", task["id"], semana=task["semana"], estado=task["estado"])
    return public(task)


@app.patch("/api/tasks/{task_id}")
def update_task(task_id: str, body: TaskUpdate, user: str = Depends(current_user)):
    check_id(task_id)
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(400, "Nada para actualizar")
    if changes.get("estado") is not None:
        check_column(changes["estado"])
    if changes.get("responsable"):
        current = storage.get(task_id)
        check_responsable(changes["responsable"], (current or {}).get("responsable"))
    changes.update({"modificadoPor": user, "modificadoEn": now_iso()})
    task = storage.update(task_id, changes)
    if task is None:
        raise HTTPException(404, "Tarea no encontrada")
    audit(user, "update", task_id, campos=sorted(k for k in changes if k not in ("modificadoPor", "modificadoEn")))
    return public(task)


@app.delete("/api/tasks/{task_id}", status_code=204)
def delete_task(task_id: str, user: str = Depends(current_user)):
    check_id(task_id)
    if storage.get(task_id) is None:
        raise HTTPException(404, "Tarea no encontrada")
    # Borrado lógico: el documento queda en la base para auditoría.
    storage.update(task_id, {"eliminado": True, "eliminadoPor": user, "eliminadoEn": now_iso()})
    audit(user, "delete", task_id)
    return None


# --- Comentarios ------------------------------------------------------------
@app.get("/api/tasks/{task_id}/comments")
def list_comments(task_id: str, user: str = Depends(current_user)):
    """Comentarios de una tarea, del más nuevo al más viejo (incluye sus adjuntos)."""
    check_id(task_id)
    if storage.get(task_id) is None:
        raise HTTPException(404, "Tarea no encontrada")
    return [public_comment(c) for c in storage.list_comments(task_id)]


@app.post("/api/tasks/{task_id}/comments", status_code=201)
def add_comment(task_id: str, body: CommentCreate, user: str = Depends(current_user)):
    check_id(task_id)
    if storage.get(task_id) is None:
        raise HTTPException(404, "Tarea no encontrada")
    comment = storage.add_comment(task_id, {"autor": user, "texto": body.texto, "creadoEn": now_iso(), "eliminado": False})
    audit(user, "comment_create", task_id, comment_id=comment["id"])
    return public_comment(comment)


@app.delete("/api/tasks/{task_id}/comments/{comment_id}", status_code=204)
def delete_comment(task_id: str, comment_id: str, user: str = Depends(current_user)):
    check_id(task_id)
    check_id(comment_id)
    comment = storage.get_comment(task_id, comment_id)
    if comment is None:
        raise HTTPException(404, "Comentario no encontrado")
    if comment.get("autor") != user:
        log("WARNING", "Intento de borrar comentario ajeno", user=user, task_id=task_id, comment_id=comment_id)
        raise HTTPException(403, "Solo el autor puede eliminar su comentario")
    storage.delete_comment(task_id, comment_id, {"eliminadoPor": user, "eliminadoEn": now_iso()})
    audit(user, "comment_delete", task_id, comment_id=comment_id)
    return None


# --- Archivos adjuntos (descripción y comentarios) --------------------------
@app.get("/api/tasks/{task_id}/attachments")
def list_task_attachments(task_id: str, user: str = Depends(current_user)):
    """Adjuntos pertenecientes a la descripción de la tarea."""
    check_id(task_id)
    if storage.get(task_id) is None:
        raise HTTPException(404, "Tarea no encontrada")
    return [public_attachment(a) for a in storage.list_task_attachments(task_id)]


@app.post("/api/tasks/{task_id}/attachments", status_code=201)
async def upload_task_attachment(task_id: str, request: Request, user: str = Depends(current_user)):
    check_id(task_id)
    if storage.get(task_id) is None:
        raise HTTPException(404, "Tarea no encontrada")
    filename, content_type, content = await _read_upload(request)
    att = storage.add_attachment(
        task_id,
        {
            "comment_id": None,
            "nombre": filename,
            "content_type": content_type,
            "autor": user,
            "creadoEn": now_iso(),
        },
        content,
    )
    audit(user, "attachment_create", task_id, attachment_id=att["id"], destino="descripcion", tamano=att["tamano"])
    return public_attachment(att)


@app.post("/api/tasks/{task_id}/comments/{comment_id}/attachments", status_code=201)
async def upload_comment_attachment(task_id: str, comment_id: str, request: Request, user: str = Depends(current_user)):
    check_id(task_id)
    check_id(comment_id)
    if storage.get(task_id) is None:
        raise HTTPException(404, "Tarea no encontrada")
    comment = storage.get_comment(task_id, comment_id)
    if comment is None:
        raise HTTPException(404, "Comentario no encontrado")
    if comment.get("autor") != user:
        raise HTTPException(403, "Solo el autor puede adjuntar archivos a su comentario")
    filename, content_type, content = await _read_upload(request)
    att = storage.add_attachment(
        task_id,
        {
            "comment_id": comment_id,
            "nombre": filename,
            "content_type": content_type,
            "autor": user,
            "creadoEn": now_iso(),
        },
        content,
    )
    audit(user, "attachment_create", task_id, attachment_id=att["id"], destino="comentario", comment_id=comment_id, tamano=att["tamano"])
    return public_attachment(att)


@app.get("/api/tasks/{task_id}/attachments/{att_id}")
def get_attachment(task_id: str, att_id: str, download: bool = False, user: str = Depends(current_user)):
    check_id(task_id)
    check_id(att_id)
    if storage.get(task_id) is None:
        raise HTTPException(404, "Tarea no encontrada")
    att = storage.get_attachment(task_id, att_id)
    source = storage.get_attachment_source(task_id, att_id)
    if att is None or source is None:
        raise HTTPException(404, "Archivo adjunto no encontrado")

    ctype = (att.get("content_type") or "application/octet-stream").split(";", 1)[0].strip().lower()
    inline_ok = (ctype in SAFE_INLINE_TYPES) and not download
    disp = _content_disposition("inline" if inline_ok else "attachment", att.get("nombre") or "adjunto")
    media_type = ctype if inline_ok else "application/octet-stream"
    headers = {
        "Content-Disposition": disp,
        "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox",
        "Cache-Control": "private, max-age=3600",
    }
    if isinstance(source, Path):
        return FileResponse(source, media_type=media_type, headers=headers)
    return Response(content=source, media_type=media_type, headers=headers)


@app.delete("/api/tasks/{task_id}/attachments/{att_id}", status_code=204)
def delete_attachment(task_id: str, att_id: str, user: str = Depends(current_user)):
    check_id(task_id)
    check_id(att_id)
    if storage.get(task_id) is None:
        raise HTTPException(404, "Tarea no encontrada")
    att = storage.get_attachment(task_id, att_id)
    if att is None:
        raise HTTPException(404, "Archivo adjunto no encontrado")
    if att.get("comment_id") and att.get("autor") != user:
        log("WARNING", "Intento de borrar adjunto de comentario ajeno", user=user, task_id=task_id, attachment_id=att_id)
        raise HTTPException(403, "Solo el autor puede eliminar adjuntos de su comentario")
    storage.delete_attachment(task_id, att_id, {"eliminadoPor": user, "eliminadoEn": now_iso()})
    audit(user, "attachment_delete", task_id, attachment_id=att_id)
    return None


# --- Columnas ---------------------------------------------------------------
@app.get("/api/columns")
def list_columns(user: str = Depends(current_user)):
    return [public_column(c) for c in storage.list_columns()]


@app.post("/api/columns", status_code=201)
def create_column(body: ColumnCreate, user: str = Depends(current_user)):
    cols = storage.list_columns()
    if len(cols) >= MAX_COLUMNS:
        raise HTTPException(400, f"Máximo {MAX_COLUMNS} columnas")
    if any(c["nombre"].lower() == body.nombre.lower() for c in cols):
        raise HTTPException(409, "Ya existe una columna con ese nombre")
    ts = now_iso()
    orden = max((c.get("orden", 0) for c in cols), default=0) + 1000
    col = storage.create_column({**body.model_dump(), "orden": orden, "creadoPor": user, "creadoEn": ts,
                                 "modificadoPor": user, "modificadoEn": ts, "eliminado": False})
    audit(user, "column_create", None, column_id=col["id"], nombre=col["nombre"])
    return public_column(col)


@app.put("/api/columns/order")
def reorder_columns(body: ColumnOrder, user: str = Depends(current_user)):
    current = {c["id"] for c in storage.list_columns()}
    if len(body.ids) != len(set(body.ids)) or set(body.ids) != current:
        raise HTTPException(409, "El orden enviado no coincide con las columnas actuales; recargá la página")
    storage.reorder_columns(body.ids, {"modificadoPor": user, "modificadoEn": now_iso()})
    audit(user, "column_reorder", None, orden=body.ids)
    return [public_column(c) for c in storage.list_columns()]


@app.patch("/api/columns/{col_id}")
def update_column(col_id: str, body: ColumnUpdate, user: str = Depends(current_user)):
    check_id(col_id)
    if storage.get_column(col_id) is None:
        raise HTTPException(404, "Columna no encontrada")
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if not changes:
        raise HTTPException(400, "Nada para actualizar")
    if "nombre" in changes and any(
        c["id"] != col_id and c["nombre"].lower() == changes["nombre"].lower() for c in storage.list_columns()
    ):
        raise HTTPException(409, "Ya existe una columna con ese nombre")
    storage.update_column(col_id, {**changes, "modificadoPor": user, "modificadoEn": now_iso()})
    audit(user, "column_update", None, column_id=col_id, campos=sorted(changes))
    return public_column(storage.get_column(col_id))


@app.delete("/api/columns/{col_id}", status_code=204)
def delete_column(col_id: str, user: str = Depends(current_user)):
    check_id(col_id)
    if storage.get_column(col_id) is None:
        raise HTTPException(404, "Columna no encontrada")
    if len(storage.list_columns()) <= 1:
        raise HTTPException(400, "Tiene que quedar al menos una columna")
    if storage.column_has_tasks(col_id):
        raise HTTPException(409, "La columna tiene tareas (en esta u otras semanas). Movelas antes de eliminarla.")
    storage.update_column(col_id, {"eliminado": True, "eliminadoPor": user, "eliminadoEn": now_iso()})
    audit(user, "column_delete", None, column_id=col_id)
    return None


@app.post("/api/tasks/move-pending")
def move_pending(body: MovePending, user: str = Depends(current_user)):
    if body.desde == body.hacia:
        raise HTTPException(400, "Las semanas deben ser distintas")
    finales = {c["id"] for c in storage.list_columns() if c.get("final")}
    moved = storage.move_pending(body.desde, body.hacia, {"modificadoPor": user, "modificadoEn": now_iso()}, finales)
    audit(user, "move_pending", None, desde=body.desde, hacia=body.hacia, cantidad=len(moved))
    return {"movidas": len(moved)}


# ---------------------------------------------------------------------------
# Frontend
# ---------------------------------------------------------------------------
@app.get("/", include_in_schema=False)
def index(user: str = Depends(current_user)):
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
