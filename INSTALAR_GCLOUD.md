# Instalar y configurar gcloud (Ubuntu / Debian)

Guía para instalar la CLI de Google Cloud (`gcloud`) y dejarla lista para correr `./deploy.sh`.

## 1. Instalar

```bash
sudo apt-get update
sudo apt-get install -y apt-transport-https ca-certificates gnupg curl

curl https://packages.cloud.google.com/apt/doc/apt-key.gpg \
  | sudo gpg --dearmor -o /usr/share/keyrings/cloud.google.gpg

echo "deb [signed-by=/usr/share/keyrings/cloud.google.gpg] https://packages.cloud.google.com/apt cloud-sdk main" \
  | sudo tee /etc/apt/sources.list.d/google-cloud-sdk.list

sudo apt-get update && sudo apt-get install -y google-cloud-cli
```

El paquete ya incluye `gcloud beta`, que es lo que usa `deploy.sh`. No hace falta instalar componentes adicionales.

Para verificar que quedó instalada:

```bash
gcloud --version
```

## 2. Iniciar sesión

```bash
gcloud auth login
```

Se abre el navegador: entrá con la cuenta que tiene acceso al proyecto.

Para ver qué cuenta quedó activa:

```bash
gcloud auth list
```

## 3. Elegir el proyecto

```bash
gcloud config set project ID_DEL_PROYECTO
```

Ejemplo:

```bash
gcloud config set project playground-s-11-d0d65361
```

Para verificar la configuración:

```bash
gcloud config list
```

## 4. Desplegar

Con gcloud listo, volvé a la carpeta del proyecto y corré el script:

```bash
cd kanban-semanal

export PROJECT_ID="ID_DEL_PROYECTO"
export ALLOWED_DOMAIN="dominio-de-tu-cuenta"          # lo que va después de la @ en "gcloud auth list"

# Elegí una de las dos opciones:
export ACCESS_GROUP="equipo@dominio"                   # recomendado: un grupo de Google
# export ACCESS_MEMBER="user:tu-cuenta@dominio"        # para pruebas: un usuario puntual

./deploy.sh
```

## Problemas comunes

| Error | Solución |
|---|---|
| `gcloud: orden no encontrada` | gcloud no está instalado, o hay que abrir una terminal nueva después de instalarlo. |
| `You do not currently have an active account selected` | Ejecutá `gcloud auth login`. |
| `The project property is set to the empty string` | Ejecutá `gcloud config set project ID_DEL_PROYECTO`. |
| `PERMISSION_DENIED` | La cuenta no tiene permisos suficientes en el proyecto. En un sandbox de cursos, algunas APIs pueden estar bloqueadas. |
