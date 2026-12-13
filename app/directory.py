"""Directorio local opcional de personas.

En modo local devuelve `None` por defecto para que el campo "Responsable" permita ingresar
libremente cualquier usuario o nombre con autocompletado de las tareas existentes.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from .auth import AuthSettings


class Directory:
    def __init__(self, settings: AuthSettings, log: Callable[..., None], **_kwargs: Any):
        self.s = settings
        self.log = log

    @property
    def enabled(self) -> bool:
        return False

    def people(self) -> Optional[list[dict[str, str]]]:
        return None

    def lookup(self) -> Optional[dict[str, str]]:
        people = self.people()
        return None if people is None else {p["email"]: p["nombre"] for p in people}
