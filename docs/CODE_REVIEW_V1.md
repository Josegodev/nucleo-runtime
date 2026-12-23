# Análisis local y edición supervisada de un archivo

## Uso desde el escritorio

Ejecuta `locales-run --nucleo` para analizar. Para editar, cierra la ventana principal y ejecuta `locales-run --nucleo --editar` con una clave autorizada del perfil `admin`. Si has exportado otra clave, puedes anteponer `env -u NUCLEO_API_KEY` al comando para que vuelva a solicitarla. Elige un modelo de texto instalado en Ollama, por ejemplo `qwen2.5-coder:7b`.

Aprueba un [inventario](INVENTORY_V1.md) con profundidad 4, selecciona un archivo en **Archivos** y pulsa **Revisar código**. La opción **Analizar** devuelve una explicación. Para ensayar una edición elige `app/tools/local/echo_tool.py`, pide cambiar la descripción al español, pulsa **Proponer cambio** y revisa la comparación. Las líneas con `-` se quitan y las de `+` se añaden. **Descartar** termina la propuesta sin escribir. **Aplicar cambio** exige una segunda confirmación y conserva una copia del original.

## Frontera code.v1

La API productiva monta `/agent/v1/code` solo si las tareas están habilitadas y existe la sesión de código creada por el lanzador. A las comprobaciones Bearer, sesión de escritorio y origen local del inventario se añade `X-Nucleo-Code`, un valor aleatorio de cada arranque que no debe registrarse. Se mantiene una instancia de Uvicorn y un solo proceso. El lanzamiento manual de la fase de inventario no habilita por sí solo esta API.

| Operación | Petición | Efecto |
| --- | --- | --- |
| Solicitar análisis o propuesta | `POST /agent/v1/code` con `X-Idempotency-Key` UUID v4 y JSON `inventory_id`, `path`, `model`, `instruction` y `propose` booleano | Comprueba que el fichero procede del inventario ejecutado en esta sesión. El servidor lee la fuente y llama a Ollama en loopback. No escribe en el proyecto |
| Consultar | `GET /agent/v1/code/{request_id}` | Recupera la misma revisión. Permite reconciliar una respuesta perdida |
| Confirmar o descartar | `POST /agent/v1/code/{request_id}` con `trace_id` y `approved` booleano | Solo la propuesta concreta pendiente puede cambiar el archivo. Nunca se acepta texto de sustitución del cliente |

Cada respuesta de revisión identifica `version`, `request_id`, `inventory_id`, `trace_id`, `path` y `model`. Incluye `state`, `reason`, `analysis`, `diff`, `expires_at` y `backup`. Las solicitudes admiten 4096 bytes y la respuesta 128 KiB. Las rutas de inventario y los contratos de `AgentRuntime` se conservan.

1. `Inventory.source_scope` confirma el usuario, los roles, la sesión, la identidad de la raíz y la pertenencia al resultado del inventario aprobado. `PolicyEngine.evaluate_source` revalida el permiso de inventario y autoriza la operación de código. Este recorrido usa una API específica de NUCLEO. Las rutas genéricas de agentes no reciben una herramienta de escritura.
2. En `ANALYZING`, `app/adapters/code_review.py` verifica el modelo en `127.0.0.1:11434/api/tags`. Exige pesos locales GGUF y capacidad de texto. Usa `/api/chat`, sin proxy, redirecciones ni proveedor alternativo. La fuente y la instrucción son datos. El modelo no obtiene permisos. Su respuesta puede variar o ser rechazada si es incompleta.
3. `ANALYZED` termina la lectura. Una propuesta `PROPOSED` requiere un único fragmento literal sin ambigüedad, validación de sintaxis sin ejecutar y una comparación generada por el servidor. Vence en cinco minutos. El cliente puede rechazarla con `REJECTED`.
4. `APPLYING` vuelve a comprobar permisos, contenido y alcance. El servidor conserva el original, escribe un archivo temporal en la misma carpeta y lo sustituye de forma atómica. `APPLIED` devuelve la ruta de recuperación. Una segunda confirmación obtiene el estado existente.
5. `DENIED`, `EXPIRED`, `CONFLICT` y `ERROR` detienen el recorrido. Si el fichero ha cambiado, hay que analizar la versión nueva. Tras perder la respuesta el cliente consulta el estado y evita repetir la escritura. Al reiniciar caducan las referencias de memoria. El límite es de 128 solicitudes de revisión por proceso.

## Límites deliberados

- Python UTF-8 no vacío, hasta 32 KiB por archivo bajo `app/` o `tests/`. Se omiten enlaces simbólicos, enlaces físicos múltiples, configuraciones y patrones de secretos. Estos filtros no garantizan la detección de todos los datos sensibles.
- Para escribir se exige modo explícito de edición, rol `admin` y uno de los destinos definidos por `is_editable` en `app/tools/local/source_files.py`. Se admiten `echo_tool.py`, `disk_info_tool.py` y `system_info_tool.py` en `app/tools/local/` y pruebas directas `tests/test_*.py` sujetas a los mismos filtros. El orquestador, la política y la autenticación están protegidos.
- Un cambio puede sumar hasta 120 líneas y 8192 bytes entre altas y bajas. Se conservan terminadores de línea y permisos básicos. No se garantiza la conservación de ACL, atributos extendidos o grupo. El proceso serializa las confirmaciones y vuelve a comprobar la identidad justo antes de reemplazar. No bloquea otros editores.
- No se ejecutan el código propuesto, las pruebas, Git ni una recarga automática al aplicar. La compilación comprueba sintaxis, no el comportamiento. Revisa el cambio antes de reiniciar o ejecutar las pruebas, ya que el código modificado puede ejecutarse entonces.

## Trazas, recuperación y pruebas

El directorio privado del inventario guarda `<trace_id>.code.jsonl` con estados y huellas. No incluye el código, la instrucción ni el análisis. La copia `<trace_id>.original` contiene el código anterior con permisos 0600 fuera del proyecto. El escritorio muestra su ruta exacta. Si falla la respuesta de escritura, revisa el archivo y la traza antes de volver a intentarlo. Conserva las copias mientras sean necesarias.

Para comprobar el cambio desde NUCLEO, ejecuta `.venv/bin/python -m pytest -q -W error tests/test_code_review.py tests/test_source_files.py tests/test_code_service.py tests/test_inventory_integration.py`. La interfaz y las pruebas de recuperación de transporte se documentan en `LOCALES/docs/REVISION_CODIGO.md`.
