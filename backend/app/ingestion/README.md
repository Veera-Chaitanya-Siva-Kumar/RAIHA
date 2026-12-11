# RAIHA — Document Intelligence, Embeddings & Semantic Search (`app.ingestion` / `app.ai`)

Phase 3, Milestones 2 and 3 implement RAIHA's modular, secure, asynchronous Document Intelligence Pipeline, provider-independent Embeddings Subsystem, Qdrant vector storage integration, and PostgreSQL-hydrated Semantic Search foundation.

## 1. Architecture Overview

```text
Document Upload (POST /api/v1/documents/upload)
    │
    ▼
Extension, MIME, Size & File Signature Validation
    │
    ▼
Local Storage Persistence (UUID-keyed relative path)
    │
    ▼
Atomic DB Commit: Document + DocumentProcessingJob (status="queued" for PDF/DOCX/TXT)
    │
    ▼
Durable PostgreSQL Worker (python -m app.ingestion.jobs.worker)
    ├── SELECT ... FOR UPDATE SKIP LOCKED atomic job claim
    ├── Lease & background heartbeat renewal + expired-lease crash recovery
    │
    ├── Extractors: PDFExtractor (pypdf) | DOCXExtractor (python-docx) | TXTExtractor (UTF/BOM/charset fallback)
    ├── TextNormalizer: NFKC Unicode cleanup, whitespace/control-char normalization, page boundaries
    ├── Metadata Builder: page/word/char counts & safe document properties
    ├── DocumentChunker: deterministic paragraph/sentence-aware chunks with configurable overlap & offsets
    │
    ▼
Transactional Persistence: DocumentExtraction + DocumentChunk rows + DocumentProcessingJob status="completed"
    │
    ▼ (if EMBEDDING_ENABLED=true)
Embedding Pipeline (job_type="embedding", batched with PG checkpointing)
    ├── EmbeddingService (Gemini `gemini-embedding-001` 1536d | OpenAI | Ollama)
    ├── QdrantVectorStore (`DocumentChunk.id` as deterministic UUID point ID, metadata-only payload)
    ├── VectorCleanupManager (`vector_cleanup_tasks` durable stale-vector & deletion reconciliation)
    │
    ▼
Semantic Search API (POST /api/v1/search/semantic)
    └── Query embedding -> Qdrant user_id-filtered search -> PostgreSQL chunk hydration & verification
```

## 2. Supported Formats & Current Limitations

| Format | Extractor | Capabilities | Current Limitations |
|---|---|---|---|
| **PDF** (`.pdf`) | `PDFExtractor` (`pypdf`) | Extracts page-by-page text, preserves `page_numbers`, total page count, and PDF title/author metadata. Detects encrypted, malformed, and image-only PDFs (`requires_ocr`). | Image-only PDFs are marked `requires_ocr`; OCR itself is deferred to a future milestone. Legacy encrypted PDFs fail cleanly without crashing. |
| **DOCX** (`.docx`) | `DOCXExtractor` (`python-docx`) | Extracts document paragraphs, heading styles (`heading_path` context), tables, and core properties without duplicating table text. | Uploaded `.doc` legacy binary files do not pass OOXML ZIP extraction and fail cleanly if processed; `.docx` requires valid `word/document.xml`. |
| **TXT** (`.txt`, `.md`) | `TXTExtractor` | Decodes UTF-8 (with or without BOM), UTF-16 BOM, and standard fallback encodings (`cp1252`, `latin-1`). Rejects binary payloads with null bytes. | Plain text files do not carry page numbers (`page_count=1`, `page_numbers=[1]` or normalized spans). |

Other formats (`CSV`, `FIGMA`, `CODE`) remain stored and downloadable via `/api/v1/documents`, staying in `processing_status="pending"` without ingestion jobs.

## 3. Durable PostgreSQL Worker

- Uses PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED` inside `ProcessingJobManager` so multiple worker instances never execute the same job concurrently.
- Each claimed job gets a lease (`INGESTION_JOB_LEASE_SECONDS`), renewed continuously by a daemon heartbeat thread while extraction runs.
- Expired leases from crashed workers are automatically recovered back to `queued` when their lease window passes.
- A partial unique PostgreSQL index (`uq_doc_active_processing_job`) enforces at most one active (`queued` or `processing`) job per `(document_id, job_type)` — independently protecting `extraction` and `embedding` jobs.
- Bounded retries (`INGESTION_JOB_MAX_ATTEMPTS`) distinguish transient failures (retried with exponential backoff) from permanent errors (`DOCUMENT_CORRUPT`, `REQUIRES_OCR`, `UNSUPPORTED_FORMAT`, `EMBEDDING_PROVIDER_NOT_CONFIGURED`).
- Extraction and chunk persistence delete prior `DocumentExtraction`/`DocumentChunk` rows inside one transaction; when embeddings are enabled, replacement chunks are indexed into Qdrant **before** obsolete point IDs are pruned via `vector_cleanup_tasks`.

### Worker Commands

Start the background worker from `backend/`:

```powershell
.\.venv\Scripts\python.exe -m app.ingestion.jobs.worker
```

Stop the worker gracefully by sending `SIGINT` (`Ctrl+C`) or `SIGTERM`; it finishes the active job and exits cleanly.

## 4. API Endpoints

All endpoints require Bearer JWT authentication and enforce both document ownership (`owner_id` / `admin`) and linked project ownership. Internal filesystem `storage_path` values are never returned.

- `GET /api/v1/documents/{document_id}/processing-status` — Current extraction & embedding status (`processing_status`, `embedding_status`, `chunks_count`, `embedded_chunks_count`, `embedded_model`, `embedded_dimensions`, `embedded_at`, `embedding_error_code`, `latest_job`, `latest_embedding_job`).
- `GET /api/v1/documents/{document_id}/chunks?limit=50&offset=0` — Paginated, deterministic chunks ordered by `chunk_index` with `page_numbers`, `start_char`, `end_char`, `token_count_estimate`, and `content_hash`.
- `POST /api/v1/documents/{document_id}/retry-processing` — Returns `202 Accepted` with a new queued extraction job, `409 Conflict` if active, or `400 Bad Request` for unsupported formats.
- `POST /api/v1/documents/{document_id}/retry-embedding` — Idempotently returns `202 Accepted` with a queued/active embedding job without re-running completed extraction (`409` while extracting, `400` if ineligible, `503` if embeddings disabled or provider unconfigured).
- `GET /api/v1/processing/jobs/{job_id}` — Detailed status for an individual extraction or embedding job.
- `POST /api/v1/search/semantic` — Authenticated, PostgreSQL-hydrated similarity search (`query`, `limit`, optional `document_id`, `project_id`, `score_threshold`) enforcing mandatory `user_id` Qdrant filters plus PostgreSQL ownership, content-hash, and model/dimension verification.

## 5. Configuration Variables

Defined in `app/core/config.py` and documented in `backend/.env.example`:

- `INGESTION_MAX_PDF_PAGES` (default `500`)
- `INGESTION_MAX_EXTRACTED_CHARS` (default `5000000`)
- `INGESTION_MAX_CHUNKS_PER_DOCUMENT` (default `5000`)
- `INGESTION_CHUNK_SIZE` (default `1000`)
- `INGESTION_CHUNK_OVERLAP` (default `150`)
- `INGESTION_JOB_MAX_ATTEMPTS` (default `3`)
- `INGESTION_JOB_LEASE_SECONDS` (default `120`)
- `INGESTION_WORKER_POLL_INTERVAL_SECONDS` (default `2.0`)
- `EMBEDDING_ENABLED` (default `false`; set `true` once `GEMINI_API_KEY` or another embedding provider and Qdrant are running)
- `EMBEDDING_PROVIDER` (default `gemini`; supports `gemini`, `openai`, `ollama`)
- `EMBEDDING_MODEL` (default `gemini-embedding-001`)
- `EMBEDDING_DIMENSIONS` (default `1536`)
- `EMBEDDING_BATCH_SIZE` (default `32`)
- `EMBEDDING_MAX_RETRIES` (default `2`)
- `QDRANT_URL` (default `http://127.0.0.1:6333`), `QDRANT_TEST_URL` (`http://127.0.0.1:6335`), `QDRANT_COLLECTION_PREFIX` (`raiha_chunks`), `QDRANT_API_KEY` (optional)

## 6. Startup, Troubleshooting & Recovery

1. **Infrastructure:** Run `docker compose up -d` in `backend/` to start PostgreSQL (`5432`/`5433`) and Qdrant `v1.20.3` (`6333`/`6335`, matching `qdrant-client>=1.20.0,<1.21.0`).
2. **Enabling Embeddings:** Set `EMBEDDING_ENABLED=true` and `GEMINI_API_KEY` (or OpenAI/Ollama config) in `backend/.env`, run the FastAPI server and `.\.venv\Scripts\python.exe -m app.ingestion.jobs.worker`.
3. **Partial Batch / Qdrant Failures:** Completed batches checkpoint PostgreSQL chunk sync markers immediately; restarting or retrying via `POST /retry-embedding` skips already-synced chunks cleanly. Pending `vector_cleanup_tasks` automatically drain on subsequent worker ticks once Qdrant recovers.

## 7. Deferred Capabilities (Future Phases)

Full RAG context assembly, LLM citation synthesis, reranking, OCR pipelines, AI Chat integration, and LangGraph multi-agent orchestration belong to Milestone 4+.
