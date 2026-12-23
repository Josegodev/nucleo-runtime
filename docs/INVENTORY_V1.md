# Inventario guiado de NUCLEO para el escritorio

## Contrato inventory.v1

La opción `NUCLEO_TASKS_ENABLED=1` monta las rutas en `app/main.py` al iniciar el proceso. Por defecto están ausentes. Para la aplicación instalada, `locales-run --nucleo` inicia el servidor, solicita la clave de NUCLEO sin mostrarla y abre el chat con el botón **Tareas NUCLEO**. El modo independiente requiere un solo proceso Uvicorn y la guía de `LOCALES/docs/LOCALES_NUCLEO_INTEGRATION.md`.

La base es `/agent/v1/inventory`. Solo se admite el cliente local en `127.0.0.1` sin cabecera `Origin`, con la autenticación Bearer existente y una cabecera `X-Nucleo-Session`. La sesión es un UUID v4 aleatorio generado al abrir el panel, que permanece en memoria. Nunca se registra. Las claves de desarrollo de `app/core/config.py` son para esta instalación local. No exponer esta API en la red.

| Operación | Petición relativa a la base | Resultado |
| --- | --- | --- |
| Disponibilidad | `GET` sin sufijo | Versión, alias `NUCLEO`, raíz absoluta, herramienta, vigencia y límites. No concede permiso |
| Preparar | `POST` sin sufijo, `X-Idempotency-Key` UUID v4, cuerpo `{"resource":"NUCLEO","max_depth":3}` | Estado completo y referencia de la propuesta |
| Consultar | `GET /{request_id}` | Instantánea de la solicitud, sin ejecutar |
| Confirmar o descartar | `POST /{request_id}` con `{"trace_id":"trace-<uuid>","approved":true}` o `false` | Estado actual y, si procede, el resultado |

Los identificadores UUID viajan en minúsculas y con guiones. Los cuerpos JSON admiten hasta 4096 bytes y la respuesta hasta 128 KiB. Se rechazan argumentos extra, rutas del cliente, tipos incorrectos y parámetros de consulta. La clave de preparación es el `request_id`. Repetirla con el mismo contenido recupera el estado. Otra profundidad o una traza distinta producen conflicto. En la continuación solo se transmite la traza y la decisión booleana.

Cada instantánea incluye los campos de disponibilidad y `request_id`, `trace_id`, `max_depth`, `revision`, `approval_required`, `expires_at` en UTC, `policy`, `reason`, `state` y `result`. El resultado solo existe en `EXECUTED`. Incluye `files` con `path` relativo, `depth` y `size_bytes`, más `count`, `scanned`, `skipped`, `skipped_symlinks`, `duration_ms`, `truncated` y `limit_reason`. Una lista vacía válida tiene un conteo explícito. Una respuesta HTTP vacía o con datos incoherentes no confirma el éxito.

## Autoridad y estados

1. `app/api/routes/inventory.py` recibe el contexto de `get_execution_context`. `app/services/inventory.py` usa `AgentService` con `AgentRuntime`, el registro productivo y el `Planner` determinista explícito. Esta combinación desactiva la ampliación por modelos. La solicitud fija `backend=local`, la herramienta registrada y `proposal_only` en simulación. El motor evalúa `PolicyEngine`, resuelve y valida la herramienta y guarda la propuesta sin invocar `run`.
2. En `PROPOSED` solo se puede descartar o confirmar la propuesta concreta. Se vinculan usuario, nombre de clave, sesión, roles, revisión, raíz, dispositivo e inodo, límites y argumentos. La vigencia es de 300 segundos medidos con reloj monotónico. La caducidad se comprueba al consultar o continuar. Cualquier cambio incompatible en las reglas requiere actualizar la revisión y reiniciar el proceso.
3. La confirmación marca `APPROVED` bajo exclusión mutua. Este estado indica trabajo en curso. El motor reclama la propuesta con `ApprovalStore.transition_if_state`, reevalúa permisos, resuelve en `ToolRegistry`, valida los argumentos, ejecuta una lectura y valida la salida. Otras confirmaciones obtienen el estado actual. Descartar en curso no cancela la herramienta.
4. `EXECUTED`, `REJECTED`, `DENIED`, `EXPIRED` y `ERROR` son finales. Una interfaz que pierde la respuesta solo debe consultar el estado. Si no puede confirmarlo, debe indicarlo y evitar la repetición automática.

El almacén de aprobación usa un directorio privado distinto por proceso. Verifica los datos en cada lectura frente a la huella de la última escritura del proceso. Las rutas generales `/agent/run` y `/agent/approve` conservan su propio almacén y sus contratos. Los ficheros de un arranque anterior sirven para diagnóstico y no autorizan la ejecución tras reiniciar. Se aceptan hasta 256 solicitudes distintas por proceso, sin reciclar claves. No hay coordinación entre procesos.

## Recurso y límites

`ProjectInventoryTool` fija la raíz al repositorio de NUCLEO en el servidor. La interfaz selecciona el alias disponible. Las pruebas usan directorios temporales mediante el constructor de la herramienta. La operación enumera nombres y tamaños de ficheros regulares. No abre su contenido, ejecuta programas ni modifica el proyecto.

- Profundidad de 1 a 5, por defecto 3. Se detiene el descenso al llegar al límite pedido.
- Hasta 500 archivos, 4096 nombres examinados, 65 536 bytes del resultado de la herramienta y 2000 ms de plazo cooperativo. `limit_reason` distingue `max_files`, `max_scanned`, `max_bytes` y `timeout_ms`. Se omite la lista parcial de una carpeta si se interrumpe al enumerar sus nombres. Las rutas devueltas quedan ordenadas.
- Se excluyen ocultos, dependencias, cachés, credenciales por nombre, binarios pesados, ficheros de más de 16 MiB, nombres no representables y dispositivos distintos. `limits.exclusions` publica los patrones. Los enlaces detectados se cuentan aparte, excepto si su nombre ya estaba excluido.
- Linux abre cada componente del directorio sin seguir enlaces, usando descriptores y comprobando la identidad de la raíz y de los subdirectorios. El inventario refleja un árbol que puede cambiar durante el recorrido. No garantiza una instantánea del disco, aislamiento de montajes del mismo dispositivo ni interrupción de llamadas al sistema bloqueadas.

## Errores y trazas

| HTTP | Interpretación |
| --- | --- |
| 401, 403 | Falta autenticación, clave inválida u origen ajeno al cliente local |
| 404 | `unknown_request` para referencias ajenas o perdidas. Si falta la ruta, comprobar el interruptor y la versión |
| 409 | `request_conflict` por cambio de contenido o traza |
| 413, 422 | Cuerpo demasiado grande o solicitud inválida |
| 429 | Límite de solicitudes del proceso |
| 500, 503 | Respuesta no válida o recurso no disponible. Consultar antes de considerar una nueva acción |

Una denegación de política también se expresa en una instantánea `DENIED`. El estado del inventario y los motivos para el usuario se registran en `${XDG_STATE_HOME:-$HOME/.local/state}/nucleo/inventory/<arranque>/<trace_id>.events.jsonl`. El JSON contiguo contiene la propuesta y las transiciones realizadas por el motor. El archivo de eventos recoge también las invalidaciones y la caducidad decididas antes de llamar al motor, por lo que un JSON de propuesta aislado puede seguir mostrando `PROPOSED`. No registrar claves ni la cabecera de sesión. Los metadatos de archivos de los resultados permanecen en disco hasta la limpieza manual.

## Comprobación

Desde NUCLEO, ejecutar `.venv/bin/python -m pytest -q -W error tests/test_inventory_integration.py tests/test_project_inventory_tool.py tests/test_approval_gate.py tests/test_policy_tool_contract.py`. Las pruebas incluyen doble aprobación concurrente, alteración, expiración, denegación, ausencia de tráfico de proveedores y fallo del registro. La prueba con ambos servicios se describe en la guía del escritorio.
