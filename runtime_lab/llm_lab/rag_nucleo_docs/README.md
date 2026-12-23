# rag_nucleo_docs

Módulo de retrieval determinista para documentación Markdown de NUCLEO en `llm_lab`.

## Retrieval behavior

Search uses the same tokenization as indexing and removes common English and Spanish question words. A result must cover at least half the distinct remaining query terms. At equal coverage, heading matches rank first, followed by stable source and line order. This lexical heuristic can miss relevant passages in longer questions. It does not measure entailment.

Rebuild and check the local index from the repository root with `python -m runtime_lab.llm_lab.rag_nucleo_docs.smoke_test`. The assertions check retrieved text and sources on a small fixed corpus of questions. New documentation can change rankings.

## Propósito

Indexa documentación viva de NUCLEO y recupera evidencia determinista para preguntas de arquitectura y HARDENING. Ayuda a inspeccionar coherencia interna de documentación.

## Alcance

Permitido:
- Leer archivos `.md` del repositorio NUCLEO.
- Fragmentar Markdown por encabezados.
- Construir índice léxico local.
- Consultar documentación.
- Devolver evidencia con rangos de archivo y línea.

Prohibido:
- Importar `app/`.
- Llamar a `AgentService`, `AgentRuntime`, `Planner`, `PolicyEngine`, `ToolRegistry`, `Tools`.
- Acceder a `CONTROL_OPERATIVO`.
- Copiar documentación fuente como fuente de verdad nueva.
- Modificar comportamiento de runtime NUCLEO.
- Integrar lógica LLM (generación, prompts, llamadas a modelos).

## Separación de responsabilidades

- **Retrieval/Evidence (Determinista)**: Este módulo maneja retrieval y empaquetado de evidencia. NO contiene lógica LLM.
- **Generación LLM (Experimental)**: La generación con LLM se maneja en `llm_rag_answer.py` del directorio padre `llm_lab`, que consume `evidence.build_evidence_package` y llama a modelos vía `model_adapter.call_model`.

## Arquitectura

```text
Archivos Markdown vivos de NUCLEO
        ↓
ingest_md.py
        ↓
chunk_md.py
        ↓
build_index.py
        ↓
.index/md_chunks_index.json
        ↓
query_index.py
        ↓
evidence.py (empaquetado determinista)
        ↓
Consumido por llm_rag_answer.py (generación LLM)
```

## Estado

Este módulo es determinista y no depende de LLM. Sirve como base sólida para integración futura opcional en runtime NUCLEO.

Ejemplo de ejecución determinista:
```bash
python3 -m runtime_lab.llm_lab.rag_nucleo_docs.rag_answer "Qué hace dry_run=True?"
```

## Endpoint HTTP local

El RAG tambien puede exponerse como API HTTP de solo lectura desde
`runtime_lab/llm_lab/nucleo_rag_api.py`.

Este endpoint:
- devuelve solo evidencia documental
- reutiliza `rag_nucleo_docs/search.py`
- no llama modelos LLM
- no ejecuta tools
- no importa ni modifica el runtime principal

Levantar el endpoint desde la raiz del repositorio:

```bash
uvicorn runtime_lab.llm_lab.nucleo_rag_api:app --reload --port 9000
```

Probar health:

```bash
curl http://localhost:9000/health
```

Probar busqueda de evidencia:

```bash
curl -X POST http://localhost:9000/nucleo-rag/query \
  -H "Content-Type: application/json" \
  -d '{"query":"dry_run","top_k":3}'
```

Contrato de respuesta:

```json
{
  "status": "EVIDENCE_FOUND | EVIDENCE_NOT_FOUND | ERROR",
  "evidence": [
    {
      "text": "string",
      "source": "string",
      "score": 0.0
    }
  ],
  "error": null
}
```
