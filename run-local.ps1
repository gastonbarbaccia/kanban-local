# Levanta el Kanban localmente en Windows usando SQLite (persiste en .\data\kanban.db).
# Uso: .\run-local.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# 1. Cargar variables desde .env si existe
if (Test-Path ".env") {
    Get-Content ".env" | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $parts = $line.Split("=", 2)
            $key = $parts[0].Trim()
            $val = $parts[1].Trim().Trim('"').Trim("'")
            if (-not [Environment]::GetEnvironmentVariable($key, "Process")) {
                [Environment]::SetEnvironmentVariable($key, $val, "Process")
            }
        }
    }
}

# 2. Buscar o crear entorno virtual
$pythonExe = $null
if (Test-Path "venv\Scripts\python.exe") {
    $pythonExe = "venv\Scripts\python.exe"
} elseif (Test-Path ".venv\Scripts\python.exe") {
    $pythonExe = ".venv\Scripts\python.exe"
} else {
    Write-Host "Creando entorno virtual en .\venv ..."
    python -m venv venv
    $pythonExe = "venv\Scripts\python.exe"
    & $pythonExe -m pip install -r requirements.txt
}

$port = if ($env:PORT) { $env:PORT } else { "8080" }
if (-not $env:SQLITE_PATH) {
    $env:SQLITE_PATH = "data/kanban.db"
}
Remove-Item Env:USE_MEMORY_DB -ErrorAction SilentlyContinue
Remove-Item Env:DEV_USER -ErrorAction SilentlyContinue

Write-Host ""
Write-Host "Base SQLite: $env:SQLITE_PATH"
Write-Host "Abri:        http://localhost:$port   (Ctrl+C para cortar)"
Write-Host "Nota:        En el primer inicio de sesion se registran tu usuario y clave."
Write-Host ""

& $pythonExe -m uvicorn app.main:app --host 127.0.0.1 --port $port
