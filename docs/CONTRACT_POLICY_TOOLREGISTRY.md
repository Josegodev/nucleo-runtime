# Contract: PolicyEngine -> Payload Validation -> ToolRegistry

Fecha: 2026-05-02

## 1. Estado actual entendido

El contrato critico del core es:

```text
PlannedAction
-> PolicyEngine.evaluate(...)
-> ToolRegistry.get(...)
-> BaseTool.validate_input(...)
-> BaseTool.run(...)
-> BaseTool.validate_output(...)
```

En lenguaje sencillo: una tool solo debe ejecutarse si la accion esta
planificada, la policy la permite, la registry la encuentra y el payload cumple
el contrato de esa tool.

Clasificacion: CRITICO.

## 2. Problema detectado

El comportamiento ya existe en codigo, pero estaba repartido entre
`PlannedAction`, `PolicyEngine`, `ToolRegistry`, `BaseTool` y
`AgentRuntime`. Sin un documento unico, es facil confundir quien decide, quien
valida y quien ejecuta.

Ademas habia documentacion desactualizada que decia que `PolicyEngine` no
validaba payload en profundidad. El codigo actual si llama
`validate_tool_payload(...)`.

## 3. Impacto tecnico

Si este contrato se rompe, puede ocurrir alguno de estos fallos:

- Una tool desconocida llega a ejecucion.
- Una tool denegada por policy se ejecuta.
- Un payload incompleto o con campos extra llega a `tool.run(...)`.
- Un error cambia segun el punto donde falle y se vuelve dificil de auditar.

Termino clave: payload significa los argumentos estructurados enviados a una
tool. Para `echo`, el payload valido minimo es:

```json
{"text": "hola"}
```

## 4. Cambio minimo recomendado

Mantener las responsabilidades actuales y fijarlas con tests:

| Componente | Decide | No decide |
| --- | --- | --- |
| `PolicyEngine` | Autenticacion, allowlist, registro, `dry_run` booleano, payload valido, rol basico | No ejecuta tools |
| Payload validation | Forma estricta del payload segun modelo Pydantic de la tool | No autoriza usuarios |
| `ToolRegistry` | Registra/resuelve tools productivas con contrato | No ejecuta tools |
| `Tool` | Valida input/output y ejecuta su accion concreta | No decide policy |
| `AgentRuntime` | Ordena el pipeline y corta en el primer fallo controlado | No inventa payloads |

Clasificacion: CRITICO.

## 5. Explicacion pedagogica

Este contrato usa defensa en profundidad. Eso significa que no confiamos en una
sola barrera:

1. `PlannedAction` valida el payload al crear una accion planificada.
2. `PolicyEngine` vuelve a validar antes de permitir.
3. `AgentRuntime` llama `tool.validate_input(...)` justo antes de ejecutar.

La repeticion es intencionada. Si un test usa una policy falsa que devuelve
`ALLOW`, runtime todavia debe impedir que un payload invalido llegue a
`tool.run(...)`.

## 6. Pasos exactos para hacerlo

Flujo de ejecucion normal:

1. El planner devuelve `PlannedAction(status="planned")`.
2. Runtime llama `PolicyEngine.evaluate(tool_name, payload, dry_run, context)`.
3. El runtime revalida la decisión antes de usarla. Una decisión inválida o un
   permiso incompleto produce `POLICY_INVALID_RESULT`. Al aprobar, deja la
   propuesta en `ERROR` con `executed=false`.
4. Si la política devuelve `DENY`, el runtime devuelve `POLICY_DENIED`. La
   política puede haber consultado el registro para validar la existencia de
   la herramienta. El runtime no la vuelve a resolver para ejecutarla.
5. Si policy permite, runtime llama `ToolRegistry.get(tool_name)`.
6. Si la registry no encuentra tool, runtime devuelve `TOOL_NOT_FOUND`.
7. Si encuentra tool, runtime llama `tool.validate_input(payload)`.
8. Si el input falla, runtime devuelve `TOOL_INPUT_INVALID`.
9. Si `dry_run=True`, runtime no llama `tool.run(...)`.
10. Si `dry_run=False`, runtime llama `tool.run(...)` y despues
    `tool.validate_output(...)`.

## 7. Como comprobar si ha quedado bien

Tests que cubren este contrato:

- `test_policy_denial_stops_before_registry_and_tool_execution`
- `test_unknown_tool_after_policy_allow_returns_controlled_error`
- `test_policy_denies_invalid_echo_payloads`
- `test_runtime_tool_input_validation_blocks_execution_after_policy_allow`
- `test_valid_echo_payload_executes_once`
- `test_invalid_policy_result_stops_before_registry_and_tool`
- `test_tool_registry_rejects_duplicate_names`
- `test_tool_registry_rejects_tool_without_contract`
- `test_tool_registry_rejects_name_outside_closed_tool_set`

Comando:

```bash
.venv/bin/python -m pytest -q
```

El cierre del núcleo local exige que la suite completa pase, incluidos estos casos.

- Un permiso que pierde el campo de rol se detiene tanto en ejecución directa
  como al aprobar una propuesta. Ninguna de las dos rutas llama a la herramienta.
- El planificador predeterminado y la política usan el registro del runtime.
  Con el registro vacío, el resultado es `no_plan`.
- Los argumentos omitidos pueden tomar valores predeterminados. Un booleano,
  una lista, un número o texto vacío se rechazan aunque equivalgan a falso.
- `disk_info` devuelve `ok` para un directorio válido. Una ruta inexistente
  produce `tool_reported_error` y la traza de la herramienta indica `error`.

El catálogo vigente se consulta con `GET /tools`. La validación cubre una
acción por solicitud. La delegación entre agentes queda fuera del cierre.

## 8. Riesgos o dudas pendientes

- INFORMATIVO. El adaptador de Ollama se comparte desde `app/adapters/ollama.py`.
  [La prueba de empaquetado](../tests/test_packaged_runtime.py) ejecuta la ruta
  local con una copia que contiene únicamente `app/`.
- CRÍTICO. Las pruebas de aprobación cubren reintentos secuenciales. Antes de
  admitir varios procesos hay que resolver la recuperación de una acción
  ya invocada cuyo resultado no se pudo guardar.
- PREMATURO. Dividir el orquestador en más componentes requiere evidencia
  de un beneficio concreto y pruebas de compatibilidad.
