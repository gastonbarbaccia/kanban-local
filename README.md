# Kanban Semanal — Edición Local (SQLite + Docker)

Tablero Kanban semanal autohospedado, diseñado para ejecutarse **100% en local o en Docker** sin dependencias en la nube:

- **Base de datos SQLite y adjuntos** persistentes (`data/kanban.db` y `data/attachments/`).
- **Archivos adjuntos en descripción y comentarios**: soporte para adjuntar imágenes (con miniatura y vista previa) y cualquier documento mediante botón, arrastrar y soltar (*drag & drop*) o pegar desde el portapapeles (`Ctrl+V`).
- **Credenciales en el primer login**: la primera vez que ingresás en `/auth/login`, el usuario y la contraseña que escribas quedan registrados en SQLite (hash `PBKDF2-HMAC-SHA256`) como credenciales de acceso para los siguientes ingresos.
- **Dockerizado**: listo para levantar con `docker compose` o `docker run` persistiendo los datos en `./data`.

---

## 1. Ejecutar con Docker (recomendado)

### Con Docker Compose

```bash
docker compose up -d --build
```

Luego abrí **http://localhost:8080** en el navegador.

- En el **primer ingreso**, definí tu usuario y contraseña y hacé clic en **Guardar e ingresar**.
- La base de datos SQLite queda guardada en `./data/kanban.db` en tu máquina, por lo que las tareas, columnas, comentarios y usuario se conservan aunque reinicies o recrees el contenedor.

Para ver logs o detenerlo:

```bash
docker compose logs -f
docker compose down
```

### Solo con `docker build` y `docker run`

```bash
docker build -t kanban-local .
docker run -d --name kanban-local -p 8080:8080 -v "${PWD}/data:/data" kanban-local
```

---

## 2. Ejecutar localmente sin Docker (Python 3.12+)

### En Windows (PowerShell o doble clic)

```powershell
.\run-local.ps1
```

*(También podés ejecutar `run-local.bat` con doble clic).*

### En Linux / macOS / Git Bash

```bash
./dev-local.sh
```

El script crea el entorno virtual `venv` automáticamente si no existe, instala `requirements.txt`, configura `SQLITE_PATH=data/kanban.db` y levanta el servidor en **http://localhost:8080**.

---

## 3. Variables de entorno opcionales (`.env`)

Podés ajustar estos valores en el archivo `.env` (ver `.env.example`):

| Variable | Valor por defecto | Descripción |
| --- | --- | --- |
| `PORT` | `8080` | Puerto HTTP de escucha |
| `SQLITE_PATH` | `data/kanban.db` (`/data/kanban.db` en Docker) | Ruta del archivo SQLite |
| `SESSION_HOURS` | `8` | Duración de la sesión autenticada (en horas) |
| `SESSION_SECRET` | *(autogenerado en SQLite)* | Secreto para firmar la cookie de sesión |
| `ALLOWED_DOMAIN` | *(vacío)* | Opcional: exige que el campo responsable sea email `@dominio` |

---

## 4. Restablecer usuario y contraseña

Si olvidaste la contraseña configurada en el primer inicio de sesión y querés volver a registrar tus credenciales **sin perder tus tareas**:

```bash
python -c "import sqlite3; c = sqlite3.connect('data/kanban.db'); c.execute('DELETE FROM users'); c.commit()"
```

Al volver a abrir `http://localhost:8080/auth/login`, el sistema mostrará nuevamente el modo de **Primer ingreso** para definir un nuevo usuario y clave.

---

## 5. Pruebas automatizadas

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
```
