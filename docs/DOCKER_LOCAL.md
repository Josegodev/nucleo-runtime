# Docker local minimo

Este documento describe una dockerizacion local minima de NUCLEO.

No es un despliegue cloud, no usa Kubernetes y no arranca componentes
experimentales como Telegram, Ollama, RAG ni servicios externos.

## Servicio

El compose define un unico servicio:

- `nucleo-api`: API FastAPI de NUCLEO ejecutada con Uvicorn.

El import path usado por Uvicorn es:

```bash
app.main:app
```

## Comandos

Construir la imagen:

```bash
docker compose build
```

Arrancar la API:

```bash
docker compose up
```

Ver el estado del servicio:

```bash
docker compose ps
```

Comprobar el endpoint de salud:

```bash
curl http://127.0.0.1:8000/health
```

Ver logs por stdout/stderr:

```bash
docker compose logs -f nucleo-api
```

Parar y limpiar el servicio:

```bash
docker compose down
```

## Configuracion

La configuracion se lee desde variables de entorno. Si existe un archivo `.env`
en la raiz del repositorio, Docker Compose lo carga. Si no existe, el servicio
arranca igualmente con los valores por defecto de la aplicacion.
