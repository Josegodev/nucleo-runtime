# Agent Contract: local_project_reviewer

Fecha: 2026-08-13

## 1. Estado actual entendido

NUCLEO ya tiene un runtime controlado para ejecutar acciones mediante este
pipeline:

```text
AgentRequest
-> Planner
-> PolicyEngine
-> ToolRegistry
-> Tool
-> AgentResponse
```

Este documento define el primer agente objetivo sobre esa logica:
`local_project_reviewer`.

Clasificacion: CRITICO.

Estado de implementacion: contrato documental, no ejecutable todavia.

## 2. Problema detectado

Antes de crear agentes nuevos hace falta cerrar que significa "agente" dentro
de NUCLEO.

Si cada agente mezcla prompts, permisos, herramientas y salida a su manera, el
sistema vuelve a ser opaco. Un agente NUCLEO debe proponer acciones y producir
resultados bajo contrato, no saltarse el runtime.

## 3. Impacto tecnico

Sin este contrato pueden aparecer estos fallos:

- El agente inspecciona rutas fuera del alcance esperado.
- El agente devuelve opiniones sin evidencia de archivos.
- El agente propone cambios grandes durante fase hardening.
- El agente ejecuta o modifica codigo cuando solo debia revisar.
- La salida cambia de forma entre ejecuciones y no se puede comparar.

Termino clave: contrato significa la forma acordada de entrada, salida,
errores y limites de una pieza del sistema.

## 4. Cambio minimo recomendado

Definir `local_project_reviewer` como agente de solo lectura en su primera
version.

Responsabilidad:

- revisar un proyecto local
- resumir su estado
- detectar riesgos de contrato, drift y hardening
- proponer un unico siguiente cambio minimo

No responsabilidad:

- no edita archivos
- no crea tools
- no ejecuta migraciones
- no instala dependencias
- no llama a proveedores LLM externos como parte obligatoria del flujo
- no revisa carpetas fuera de la raiz fija de NUCLEO

## 5. Explicacion pedagogica

Una tool hace una accion concreta. Un agente coordina una intencion usando
tools permitidas.

En NUCLEO el agente no debe ser la autoridad final. La autoridad se reparte asi:

| Pieza | Papel |
| --- | --- |
| Planner | Convierte la intencion en accion candidata |
| PolicyEngine | Decide si esa accion se permite |
| ToolRegistry | Resuelve solo tools registradas |
| Tool | Ejecuta una accion concreta |
| AgentResponse | Devuelve resultado trazable |

Por eso este agente empieza como contrato: primero cerramos que puede hacer,
despues implementamos las tools minimas.

## 6. Pasos exactos para hacerlo

### Entrada propuesta

```json
{
  "agent": "local_project_reviewer",
  "focus": "contracts",
  "max_depth": 3
}
```

Campos:

| Campo | Tipo | Regla |
| --- | --- | --- |
| `agent` | string | Debe ser `local_project_reviewer` |
| `focus` | string | Uno de `contracts`, `hardening`, `docs`, `tests`, `overview` |
| `max_depth` | integer | Entero entre 1 y 5 |

La primera tool no acepta `project_path`: inspecciona solo la raiz fija del
repositorio NUCLEO. Esto mantiene cerrada la frontera de lectura hasta que
`PolicyEngine` tenga un contrato explicito de rutas permitidas.

### Salida propuesta

```json
{
  "agent": "local_project_reviewer",
  "status": "success",
  "project": {
    "path": "/workspace/NUCLEO",
    "detected_type": "python-fastapi-runtime"
  },
  "findings": [],
  "opportunities": [],
  "next_minimal_change": {
    "classification": "CRITICO",
    "summary": "Definir como local_project_reviewer solicita project_inventory sin reglas ambiguas en el planner."
  },
  "evidence": [],
  "trace_id": "trace-id"
}
```

### Errores esperados

| Caso | Error |
| --- | --- |
| Raiz local configurada inexistente | `PROJECT_ROOT_NOT_FOUND` |
| `focus` invalido | `INVALID_REVIEW_FOCUS` |
| No hay evidencia suficiente | `INSUFFICIENT_PROJECT_EVIDENCE` |

### Tools futuras minimas

La siguiente tabla muestra la tool aprobada y las candidatas pendientes:

| Tool | Modo | Proposito |
| --- | --- | --- |
| `project_inventory` | read-only | Listar archivos relevantes de la raiz fija de NUCLEO |
| `project_text_search` | read-only | Buscar simbolos o contratos con patrones controlados |
| `project_file_excerpt` | read-only | Leer fragmentos acotados de archivos |

`project_inventory` queda aprobada con contrato propio. Las otras dos siguen
siendo INFORMATIVO hasta que tengan contrato propio.

## 7. Como comprobar si ha quedado bien

Este contrato esta bien si podemos responder sin mirar codigo nuevo:

- Que problema resuelve el agente.
- Que entrada acepta.
- Que salida debe devolver.
- Que errores son esperables.
- Que no puede hacer.
- Que tools minimas necesitara.
- Donde intervienen `PolicyEngine` y `ToolRegistry`.

Validacion manual inicial:

```bash
test -f docs/agents/local_project_reviewer.md
```

Resultado esperado:

```text
exit code 0
```

## 8. Riesgos o dudas pendientes

- CRITICO: `project_inventory` esta limitada a NUCLEO. Para revisar otra ruta,
  hace falta primero cerrar en `PolicyEngine` un contrato de rutas permitidas.
- INFORMATIVO: este agente puede convertirse en la forma formal de hacer lo que
  ahora hacemos manualmente al revisar repositorios juntos.
- PREMATURO: crear una jerarquia general de clases `Agent` antes de tener una
  primera tool read-only validada.
