"""ChromaDB retriever for local COMSOL documentation."""

from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from ..config import (
    COMSOL_RAG_ENABLE_FORMULA_OCR,
    COMSOL_RAG_MINERU_COMPLEXITY_THRESHOLD,
    COMSOL_RAG_MINERU_MODE,
    COMSOL_RAG_PDF_BACKEND,
    EMBEDDING_DIMENSION,
    EMBEDDING_MODEL,
    EMBEDDING_PROVIDER,
    KNOWLEDGE_DB_DIR,
    PDF_DIR,
)
from .embeddings import (
    DashScopeEmbeddingFunction,
    EmbeddingConfigurationError,
    EmbeddingServiceError,
    get_embedding_config,
)
from .pdf_processor import (
    API_PATTERNS,
    BOUNDARY_PATTERNS,
    EXPRESSION_PATTERNS,
    DocumentChunk,
    PDFProcessor,
    _extract_terms,
    _metadata_safe,
    _physics_hints,
    check_pdf_dependencies,
)
from .mineru_adapter import mineru_status

logger = logging.getLogger(__name__)

RERANK_FETCH_K = 40
DEFAULT_RETURN_K = 5
RERANK_METHOD = "heuristic"
COLLECTION_NAME = "comsol_docs"
CHUNK_SCHEMA_VERSION = "pdf-rag-v4-hybrid-mineru"
MANIFEST_FILE = "manifest.json"
BUILD_STATE_FILE = "build_state.json"
BATCH_ADD_SIZE = 100

DOMAIN_TERMS = {
    "boundary": 0.25,
    "condition": 0.15,
    "terminal": 0.35,
    "ground": 0.35,
    "electricpotential": 0.35,
    "heatfluxboundary": 0.4,
    "temperatureboundary": 0.4,
    "inletboundary": 0.4,
    "outletboundary": 0.4,
    "fixed": 0.3,
    "boundaryload": 0.35,
    "model.param().set": 0.4,
    "model.component()": 0.3,
    "q0": 0.3,
    "t0": 0.3,
    "u0": 0.3,
    "p0": 0.3,
    "es.norme": 0.3,
    "es.v": 0.25,
    "es.intwe": 0.3,
    "spf.u": 0.3,
    "solid.mises": 0.3,
}


@dataclass
class SearchResult:
    text: str
    source: str
    module: str
    chapter: Optional[str]
    page: Optional[int]
    score: float
    retrieval_score: float
    rerank_score: float
    metadata: Optional[dict] = None
    rerank_method: str = RERANK_METHOD
    fetch_k: int = RERANK_FETCH_K

    def to_dict(self) -> dict:
        metadata = self.metadata or {}
        return {
            "text": self.text,
            "source": self.source,
            "module": self.module,
            "chapter": self.chapter,
            "page": self.page,
            "page_start": metadata.get("page_start", self.page),
            "page_end": metadata.get("page_end", self.page),
            "chunk_type": metadata.get("chunk_type", "page"),
            "page_image_paths": metadata.get("page_image_paths", []),
            "formula_image_paths": metadata.get("formula_image_paths", []),
            "has_formula": metadata.get("has_formula", False),
            "parser_backend": metadata.get("parser_backend", ""),
            "parse_quality": metadata.get("parse_quality", ""),
            "score": self.score,
            "retrieval_score": self.retrieval_score,
            "rerank_score": self.rerank_score,
            "metadata": metadata,
            "rerank_method": self.rerank_method,
            "fetch_k": self.fetch_k,
        }


class VectorRetriever:
    def __init__(
        self,
        pdf_dir: str | Path = PDF_DIR,
        db_dir: str | Path = KNOWLEDGE_DB_DIR,
        embedding_model: str = EMBEDDING_MODEL,
    ):
        self.pdf_dir = Path(pdf_dir)
        self.db_dir = Path(db_dir)
        self.embedding_model = embedding_model
        self._client = None
        self._collection = None
        self._embedding_fn = None

    @property
    def manifest_path(self) -> Path:
        return self.db_dir / MANIFEST_FILE

    @property
    def build_state_path(self) -> Path:
        return self.db_dir / BUILD_STATE_FILE

    @property
    def is_initialized(self) -> bool:
        return self._collection is not None

    def _get_embedding_function(self):
        if self._embedding_fn is None:
            self._embedding_fn = DashScopeEmbeddingFunction()
        return self._embedding_fn

    def initialize(self, validate_manifest: bool = True) -> bool:
        try:
            import chromadb

            if validate_manifest:
                compatibility = self.check_manifest_compatibility()
                if not compatibility["compatible"] and compatibility["manifest_exists"]:
                    logger.error("Knowledge base manifest mismatch: %s", compatibility["reason"])
                    return False
                if not compatibility["compatible"] and compatibility.get("legacy_db_exists"):
                    logger.error("Legacy knowledge base found without manifest. Rebuild is required.")
                    return False

            self.db_dir.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(path=str(self.db_dir))
            self._collection = self._client.get_or_create_collection(
                name=COLLECTION_NAME,
                embedding_function=self._get_embedding_function(),
                metadata={
                    "description": "COMSOL documentation",
                    "embedding_provider": EMBEDDING_PROVIDER,
                    "embedding_model": self.embedding_model,
                    "embedding_dimension": EMBEDDING_DIMENSION,
                    "chunk_schema_version": CHUNK_SCHEMA_VERSION,
                },
            )
            return True
        except Exception as exc:
            logger.error("Failed to initialize vector store: %s", exc)
            return False

    def add_chunks(self, chunks: list[DocumentChunk]) -> int:
        if not self._collection and not self.initialize(validate_manifest=False):
            return 0
        if not chunks:
            return 0
        added = 0
        for start in range(0, len(chunks), BATCH_ADD_SIZE):
            batch = chunks[start : start + BATCH_ADD_SIZE]
            try:
                self._add_chunk_batch(batch)
                added += len(batch)
            except Exception as exc:
                logger.error("Failed to add chunk batch: %s", exc)
        return added

    def _add_chunk_batch(self, batch: list[DocumentChunk]) -> None:
        if not self._collection:
            raise RuntimeError("Vector collection is not initialized.")
        self._collection.upsert(
            ids=[chunk.chunk_id for chunk in batch],
            documents=[chunk.text for chunk in batch],
            metadatas=[self._metadata_for_chunk(chunk) for chunk in batch],
        )

    def _add_package_chunk_batch(self, batch: list[dict]) -> None:
        if not self._collection:
            raise RuntimeError("Vector collection is not initialized.")
        embedding_texts = [str(chunk["embedding_text"]) for chunk in batch]
        embeddings = self._get_embedding_function().embed(embedding_texts)
        self._collection.upsert(
            ids=[str(chunk["chunk_id"]) for chunk in batch],
            documents=[str(chunk.get("text") or chunk["embedding_text"]) for chunk in batch],
            embeddings=embeddings,
            metadatas=[_package_chunk_metadata(chunk) for chunk in batch],
        )

    def _metadata_for_chunk(self, chunk: DocumentChunk) -> dict:
        return {
            "source": chunk.source,
            "module": chunk.module,
            **({"chapter": chunk.chapter} if chunk.chapter else {}),
            **({"page": chunk.page} if chunk.page is not None else {}),
            **chunk.metadata,
        }

    def search(self, query: str, n_results: int = 5, module_filter: Optional[str] = None) -> list[SearchResult]:
        if not self._collection and not self.initialize():
            return []
        where = {"module": module_filter} if module_filter else None
        return_k = max(1, min(n_results, 20))
        fetch_k = max(RERANK_FETCH_K, return_k * 6)
        try:
            available = self._collection.count()
            if available > 0:
                fetch_k = max(1, min(fetch_k, available))
        except Exception:
            pass
        try:
            results = self._collection.query(
                query_texts=[query],
                n_results=fetch_k,
                where=where,
                include=["documents", "metadatas", "distances"],
            )
        except Exception as exc:
            logger.error("Search failed: %s", exc)
            return []
        output: list[SearchResult] = []
        documents = results.get("documents", [[]])[0] if results else []
        metadatas = results.get("metadatas", [[]])[0] if results else []
        distances = results.get("distances", [[]])[0] if results else []
        for index, doc in enumerate(documents):
            meta = metadatas[index] if index < len(metadatas) else {}
            distance = distances[index] if index < len(distances) else 1.0
            retrieval_score = 1.0 - min(float(distance), 1.0)
            rerank_score = heuristic_rerank_score(
                query=query,
                text=doc,
                source=meta.get("source", ""),
                module=meta.get("module", ""),
                retrieval_score=retrieval_score,
            )
            output.append(
                SearchResult(
                    text=doc,
                    source=meta.get("source", ""),
                    module=meta.get("module", ""),
                    chapter=meta.get("chapter") or meta.get("section_title"),
                    page=meta.get("page"),
                    score=rerank_score,
                    retrieval_score=retrieval_score,
                    rerank_score=rerank_score,
                    metadata=_search_metadata(meta),
                    fetch_k=fetch_k,
                )
            )
        ranked = sorted(output, key=lambda item: item.rerank_score, reverse=True)
        return _dedupe_and_diversify(ranked, return_k)

    def get_stats(self) -> dict:
        if not self._collection:
            return {"initialized": False, "count": 0, "modules": [], "module_count": 0}
        count = self._collection.count()
        modules = set()
        try:
            results = self._collection.get(include=["metadatas"])
            for meta in results.get("metadatas", []):
                if meta and meta.get("module"):
                    modules.add(meta["module"])
        except Exception:
            pass
        return {"initialized": True, "count": count, "modules": sorted(modules), "module_count": len(modules)}

    def clear(self) -> bool:
        if not self._client:
            self.initialize(validate_manifest=False)
        if not self._client:
            return False
        try:
            self._client.delete_collection(COLLECTION_NAME)
        except Exception:
            pass
        self._collection = None
        return True

    def read_manifest(self) -> dict:
        if not self.manifest_path.exists():
            return {}
        try:
            return json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            return {"error": f"Unable to read manifest: {exc}"}

    def read_build_state(self) -> dict:
        if not self.build_state_path.exists():
            return {}
        try:
            return json.loads(self.build_state_path.read_text(encoding="utf-8"))
        except Exception as exc:
            return {"error": f"Unable to read build state: {exc}"}

    def write_build_state(self, **updates) -> dict:
        self.db_dir.mkdir(parents=True, exist_ok=True)
        state = self.read_build_state()
        state.update(updates)
        if state.get("status") == "paused" and state.get("failure_reason"):
            state["failure_at"] = _utc_now()
        elif state.get("status") == "complete":
            state["failure_at"] = None
        state["embedding_provider"] = EMBEDDING_PROVIDER
        state["embedding_model"] = self.embedding_model
        state["embedding_dimension"] = EMBEDDING_DIMENSION
        state["chunk_schema_version"] = CHUNK_SCHEMA_VERSION
        state["updated_at"] = _utc_now()
        self.build_state_path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
        return state

    def write_manifest(self, *, pdf_files_found: int, chunks_generated: int, chunks_added: int, limit: Optional[int]) -> dict:
        config = get_embedding_config(validate=False)
        manifest = {
            "embedding_provider": EMBEDDING_PROVIDER,
            "embedding_model": self.embedding_model,
            "embedding_dimension": EMBEDDING_DIMENSION,
            "embedding_endpoint": config.endpoint,
            "chunk_schema_version": CHUNK_SCHEMA_VERSION,
            "collection_name": COLLECTION_NAME,
            "pdf_dir": str(self.pdf_dir),
            "pdf_files_found": pdf_files_found,
            "chunks_generated": chunks_generated,
            "chunks_added": chunks_added,
            "limit": limit,
            "built_at": _utc_now(),
        }
        self.db_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        return manifest

    def write_package_manifest(
        self,
        *,
        package_root: Path,
        package_manifest: dict,
        package_report: dict,
        chunks_found: int,
        chunks_generated: int,
        chunks_added: int,
        limit: Optional[int],
    ) -> dict:
        config = get_embedding_config(validate=False)
        manifest = {
            "embedding_provider": EMBEDDING_PROVIDER,
            "embedding_model": self.embedding_model,
            "embedding_dimension": EMBEDDING_DIMENSION,
            "embedding_endpoint": config.endpoint,
            "chunk_schema_version": CHUNK_SCHEMA_VERSION,
            "collection_name": COLLECTION_NAME,
            "pdf_dir": str(self.pdf_dir),
            "ingest_source": "rag_embedding_package",
            "package_root": str(package_root),
            "package_name": package_manifest.get("package_name", ""),
            "package_version": package_manifest.get("package_version", ""),
            "package_created_date": package_manifest.get("created_date", ""),
            "package_entrypoint": package_manifest.get("entrypoint_for_embedding", "chunks.jsonl"),
            "package_report": package_report,
            "pdf_files_found": int(package_report.get("pdf_count") or package_report.get("document_count") or 0),
            "chunks_found": chunks_found,
            "chunks_generated": chunks_generated,
            "chunks_added": chunks_added,
            "limit": limit,
            "built_at": _utc_now(),
        }
        self.db_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        return manifest

    def check_manifest_compatibility(self) -> dict:
        manifest = self.read_manifest()
        db_exists = (self.db_dir / "chroma.sqlite3").exists()
        if not manifest:
            build_state = self.read_build_state()
            resumable_current_build = (
                db_exists
                and build_state.get("status") in {"running", "paused"}
                and build_state.get("embedding_provider") == EMBEDDING_PROVIDER
                and build_state.get("embedding_model") == self.embedding_model
                and build_state.get("embedding_dimension") == EMBEDDING_DIMENSION
                and build_state.get("chunk_schema_version") == CHUNK_SCHEMA_VERSION
            )
            return {
                "compatible": not db_exists or resumable_current_build,
                "manifest_exists": False,
                "legacy_db_exists": db_exists and not resumable_current_build,
                "resumable_current_build": resumable_current_build,
                "reason": "legacy Chroma database has no manifest" if db_exists and not resumable_current_build else "",
            }
        expected = {
            "embedding_provider": EMBEDDING_PROVIDER,
            "embedding_model": self.embedding_model,
            "embedding_dimension": EMBEDDING_DIMENSION,
            "chunk_schema_version": CHUNK_SCHEMA_VERSION,
        }
        mismatches = {
            key: {"expected": value, "actual": manifest.get(key)}
            for key, value in expected.items()
            if manifest.get(key) != value
        }
        return {
            "compatible": not mismatches,
            "manifest_exists": True,
            "legacy_db_exists": False,
            "reason": f"manifest mismatch: {mismatches}" if mismatches else "",
            "manifest": manifest,
            "mismatches": mismatches,
        }

    def rebuild_from_package(
        self,
        package_root: str | Path,
        limit: Optional[int] = None,
        force_rebuild: bool = False,
    ) -> dict:
        package_root = Path(package_root)
        validation = _validate_embedding_package(package_root)
        chunks_path = package_root / "chunks.jsonl"
        chunks_found = int(validation.get("chunk_count", 0) or 0)
        if not validation["success"]:
            state = self.write_build_state(
                status="paused",
                stage="package_validation",
                failure_type="package_validation_error",
                failure_reason=validation["error"],
                chunks_generated=0,
                chunks_added=self._current_count(),
                package_root=str(package_root),
            )
            result = _paused_build_result(validation["error"], state, int(validation.get("pdf_count", 0) or 0))
            result["chunks_found"] = chunks_found
            return result

        compatibility = self.check_manifest_compatibility()
        manifest = self.read_manifest()
        build_state = self.read_build_state()
        same_package_resume = (
            build_state.get("status") in {"running", "paused"}
            and build_state.get("package_root") == str(package_root)
            and manifest.get("ingest_source") == "rag_embedding_package"
        )
        incompatible_package_source = (
            not force_rebuild
            and not same_package_resume
            and self._current_count() > 0
            and manifest
            and (
                manifest.get("ingest_source") != "rag_embedding_package"
                or manifest.get("package_root") != str(package_root)
                or manifest.get("limit") != limit
            )
        )
        if incompatible_package_source:
            reason = "existing knowledge base was not built from this rag_embedding_package"
            state = self.write_build_state(
                status="paused",
                stage="package_source_check",
                failure_type="package_source_mismatch",
                failure_reason=reason,
                chunks_added=self._current_count(),
                package_root=str(package_root),
            )
            result = _paused_build_result(
                f"{reason}. Run rag_build(rebuild=True, from_package=...) to replace it.",
                state,
                int(validation.get("pdf_count", 0) or 0),
            )
            result["chunks_found"] = chunks_found
            return result
        if (
            not force_rebuild
            and not compatibility["compatible"]
            and (compatibility["manifest_exists"] or compatibility.get("legacy_db_exists"))
        ):
            state = self.write_build_state(
                status="paused",
                stage="compatibility_check",
                failure_type="manifest_mismatch",
                failure_reason=compatibility["reason"],
                chunks_added=self._current_count(),
                package_root=str(package_root),
            )
            result = _paused_build_result(
                f"{compatibility['reason']}. Run rag_build(rebuild=True, from_package=...) after clearing the old knowledge_base.",
                state,
                int(validation.get("pdf_count", 0) or 0),
            )
            result["chunks_found"] = chunks_found
            return result

        config = get_embedding_config(validate=False)
        try:
            config.validate()
        except EmbeddingConfigurationError as exc:
            state = self.write_build_state(
                status="paused",
                stage="configuration",
                failure_type="configuration_error",
                failure_reason=str(exc),
                current_pdf=None,
                current_page=None,
                current_chunk_index=None,
                chunks_added=self._current_count(),
                package_root=str(package_root),
            )
            result = _paused_build_result(str(exc), state, int(validation.get("pdf_count", 0) or 0))
            result["chunks_found"] = chunks_found
            return result

        resume_state = self.read_build_state()
        resume_from = int(resume_state.get("chunks_added", 0) or 0) if not force_rebuild else 0
        if force_rebuild:
            self.clear()
            _clear_generated_visual_cache(self.db_dir)
        self.initialize(validate_manifest=False)
        self.write_build_state(
            status="running",
            stage="package_ingest",
            current_pdf=None,
            current_page=None,
            current_chunk_index=None,
            chunks_generated=0,
            chunks_added=resume_from,
            pdf_files_found=int(validation.get("pdf_count", 0) or 0),
            package_root=str(package_root),
            package_chunks_path=str(chunks_path),
            failure_reason=None,
        )

        chunks_generated = 0
        chunks_added = resume_from
        batch: list[dict] = []
        try:
            for index, chunk in enumerate(_iter_package_chunks(chunks_path, limit=limit)):
                chunks_generated += 1
                if index < resume_from:
                    continue
                batch.append(chunk)
                if len(batch) >= BATCH_ADD_SIZE:
                    self._write_package_batch_state(batch, index, chunks_generated, chunks_added)
                    self._add_package_chunk_batch(batch)
                    chunks_added += len(batch)
                    self._write_package_batch_state(batch, index, chunks_generated, chunks_added)
                    batch = []
            if batch:
                self._write_package_batch_state(batch, chunks_generated - 1, chunks_generated, chunks_added)
                self._add_package_chunk_batch(batch)
                chunks_added += len(batch)
                self._write_package_batch_state(batch, chunks_generated - 1, chunks_generated, chunks_added)
        except (EmbeddingConfigurationError, EmbeddingServiceError, Exception) as exc:
            logger.error("Package RAG build paused at recoverable checkpoint: %s", exc)
            state = self.write_build_state(
                status="paused",
                failure_type=type(exc).__name__,
                failure_reason=str(exc),
                chunks_generated=chunks_generated,
                chunks_added=chunks_added,
                package_root=str(package_root),
            )
            result = _paused_build_result(
                str(exc),
                state,
                int(validation.get("pdf_count", 0) or 0),
                chunks_generated,
                chunks_added,
            )
            result["chunks_found"] = chunks_found
            return result

        package_manifest = _read_json_file(package_root / "manifest.json")
        package_report = _read_json_file(package_root / "report.json")
        manifest = self.write_package_manifest(
            package_root=package_root,
            package_manifest=package_manifest,
            package_report=package_report,
            chunks_found=chunks_found,
            chunks_generated=chunks_generated,
            chunks_added=chunks_added,
            limit=limit,
        )
        state = self.write_build_state(
            status="complete",
            stage="complete",
            current_pdf=None,
            current_page=None,
            current_chunk_index=None,
            chunks_generated=chunks_generated,
            chunks_added=chunks_added,
            failure_type=None,
            failure_reason=None,
            package_root=str(package_root),
        )
        return {
            "pdf_files_found": manifest["pdf_files_found"],
            "chunks_found": chunks_found,
            "chunks_generated": chunks_generated,
            "chunks_added": chunks_added,
            "final_count": self._collection.count() if self._collection else 0,
            "manifest": manifest,
            "build_state": state,
        }

    def _write_package_batch_state(
        self,
        batch: list[dict],
        current_chunk_index: int,
        chunks_generated: int,
        chunks_added: int,
    ) -> None:
        first = batch[0] if batch else {}
        last = batch[-1] if batch else {}
        self.write_build_state(
            status="running",
            stage="package_embedding_batch",
            current_pdf=first.get("source_pdf"),
            current_page=first.get("page_start"),
            current_chunk_index=current_chunk_index,
            current_chunk_id=first.get("chunk_id"),
            batch_start=max(0, current_chunk_index - len(batch) + 1),
            batch_size=len(batch),
            batch_end_chunk_id=last.get("chunk_id"),
            chunks_generated=chunks_generated,
            chunks_added=chunks_added,
        )

    def rebuild_from_pdfs(self, limit: Optional[int] = None, force_rebuild: bool = False) -> dict:
        processor = PDFProcessor(self.pdf_dir, self.db_dir)
        pdf_files = processor.get_pdf_files()
        if limit is not None:
            pdf_files = pdf_files[:limit]
        compatibility = self.check_manifest_compatibility()
        if (
            not force_rebuild
            and not compatibility["compatible"]
            and (compatibility["manifest_exists"] or compatibility.get("legacy_db_exists"))
        ):
            state = self.write_build_state(
                status="paused",
                stage="compatibility_check",
                failure_type="manifest_mismatch",
                failure_reason=compatibility["reason"],
                chunks_added=self._current_count(),
            )
            return _paused_build_result(
                f"{compatibility['reason']}. Run rag_build(rebuild=True) after clearing the old knowledge_base.",
                state,
                len(pdf_files),
            )

        config = get_embedding_config(validate=False)
        try:
            config.validate()
        except EmbeddingConfigurationError as exc:
            state = self.write_build_state(
                status="paused",
                stage="configuration",
                failure_type="configuration_error",
                failure_reason=str(exc),
                current_pdf=None,
                current_page=None,
                current_chunk_index=None,
                chunks_added=self._current_count(),
            )
            return _paused_build_result(str(exc), state, len(pdf_files))

        resume_state = self.read_build_state()
        resume_from = int(resume_state.get("chunks_added", 0) or 0) if not force_rebuild else 0
        if force_rebuild:
            self.clear()
            _clear_generated_visual_cache(self.db_dir)
        self.initialize(validate_manifest=False)
        self.write_build_state(
            status="running",
            stage="start",
            current_pdf=None,
            current_page=None,
            current_chunk_index=None,
            chunks_generated=0,
            chunks_added=resume_from,
            pdf_files_found=len(pdf_files),
            failure_reason=None,
        )

        chunks_generated = 0
        chunks_added = resume_from
        all_chunks: list[DocumentChunk] = []
        try:
            for pdf_index, pdf_path in enumerate(pdf_files):
                self.write_build_state(
                    status="running",
                    stage="pdf_parse_and_visual_cache",
                    current_pdf=str(pdf_path),
                    current_pdf_index=pdf_index,
                    current_page=None,
                    current_chunk_index=None,
                    chunks_generated=chunks_generated,
                    chunks_added=chunks_added,
                )
                pdf_chunks = processor.process_pdf(pdf_path)
                chunks_generated += len(pdf_chunks)
                all_chunks.extend(pdf_chunks)
                self.write_build_state(
                    status="running",
                    stage="pdf_parse_and_visual_cache",
                    current_pdf=str(pdf_path),
                    current_pdf_index=pdf_index,
                    current_page=max((chunk.metadata.get("page_end", chunk.page or 0) for chunk in pdf_chunks), default=None),
                    current_chunk_index=len(pdf_chunks) - 1 if pdf_chunks else None,
                    chunks_generated=chunks_generated,
                    chunks_added=chunks_added,
                )

            for start in range(0, len(all_chunks), BATCH_ADD_SIZE):
                if start + BATCH_ADD_SIZE <= resume_from:
                    continue
                batch = all_chunks[start : start + BATCH_ADD_SIZE]
                first = batch[0] if batch else None
                self.write_build_state(
                    status="running",
                    stage="embedding_batch",
                    current_pdf=first.source if first else None,
                    current_page=first.metadata.get("page_start", first.page) if first else None,
                    current_chunk_index=start,
                    batch_start=start,
                    batch_size=len(batch),
                    chunks_generated=chunks_generated,
                    chunks_added=chunks_added,
                )
                self._add_chunk_batch(batch)
                chunks_added += len(batch)
                self.write_build_state(
                    status="running",
                    stage="embedding_batch",
                    current_pdf=batch[-1].source if batch else None,
                    current_page=batch[-1].metadata.get("page_end", batch[-1].page) if batch else None,
                    current_chunk_index=start + len(batch) - 1,
                    batch_start=start,
                    batch_size=len(batch),
                    chunks_generated=chunks_generated,
                    chunks_added=chunks_added,
                )
        except (EmbeddingConfigurationError, EmbeddingServiceError, Exception) as exc:
            logger.error("RAG build paused at recoverable checkpoint: %s", exc)
            state = self.write_build_state(
                status="paused",
                failure_type=type(exc).__name__,
                failure_reason=str(exc),
                chunks_generated=chunks_generated,
                chunks_added=chunks_added,
            )
            return _paused_build_result(str(exc), state, len(pdf_files), chunks_generated, chunks_added)

        manifest = self.write_manifest(
            pdf_files_found=len(pdf_files),
            chunks_generated=chunks_generated,
            chunks_added=chunks_added,
            limit=limit,
        )
        state = self.write_build_state(
            status="complete",
            stage="complete",
            current_pdf=None,
            current_page=None,
            current_chunk_index=None,
            chunks_generated=chunks_generated,
            chunks_added=chunks_added,
            failure_type=None,
            failure_reason=None,
        )
        return {
            "pdf_files_found": len(pdf_files),
            "chunks_generated": chunks_generated,
            "chunks_added": chunks_added,
            "final_count": self._collection.count() if self._collection else 0,
            "manifest": manifest,
            "build_state": state,
        }

    def _current_count(self) -> int:
        try:
            if self._collection:
                return self._collection.count()
        except Exception:
            pass
        stats = _read_chroma_stats_without_embeddings(self.db_dir)
        return int(stats.get("count", 0) or 0)


_retriever: Optional[VectorRetriever] = None


def get_retriever() -> VectorRetriever:
    global _retriever
    if _retriever is None:
        _retriever = VectorRetriever()
    return _retriever


def rag_status() -> dict:
    deps = check_pdf_dependencies()
    processor = PDFProcessor(PDF_DIR)
    mineru = mineru_status()
    modules = processor.get_available_modules()
    db_file = KNOWLEDGE_DB_DIR / "chroma.sqlite3"
    vector = VectorRetriever()
    embedding_config = get_embedding_config(validate=False)
    manifest = vector.read_manifest()
    build_state = vector.read_build_state()
    compatibility = vector.check_manifest_compatibility()
    result = {
        "success": True,
        "dependencies": deps,
        "all_deps_installed": deps.get("pymupdf", False) and deps.get("chromadb", False),
        "optional_dependencies": {"pix2text": deps.get("pix2text", False)},
        "pdf_dir": str(PDF_DIR),
        "db_dir": str(KNOWLEDGE_DB_DIR),
        "ingest_source": manifest.get("ingest_source", "pdf"),
        "embedding": embedding_config.public_dict(),
        "manifest": manifest,
        "build_state": build_state,
        "compatibility": compatibility,
        "pdf_count": len(processor.get_pdf_files()),
        "pdf_modules_available": len(modules),
        "modules_preview": [module["name"] for module in modules[:20]],
        "rerank": {
            "enabled": True,
            "method": RERANK_METHOD,
            "fetch_k": RERANK_FETCH_K,
            "default_return_k": DEFAULT_RETURN_K,
        },
        "chunking": {
            "method": "token_sentence_formula_visual_v3",
            "max_chunk_tokens": PDFProcessor.MAX_CHUNK_TOKENS,
            "overlap_tokens": PDFProcessor.CHUNK_OVERLAP_TOKENS,
            "max_chunk_size_legacy_chars": PDFProcessor.MAX_CHUNK_SIZE,
            "overlap_legacy_chars": PDFProcessor.CHUNK_OVERLAP,
            "cross_page_strategy": "complete_sentence_tail_head",
            "metadata_fields": [
                "source",
                "doc_id",
                "module",
                "page",
                "page_start",
                "page_end",
                "chunk_type",
                "title",
                "section_path",
                "section_path_text",
                "image_links",
                "table_ids",
                "formula_ids",
                "token_count",
                "is_cross_page",
                "page_image_paths",
                "visual_count",
                "visual_kinds",
                "visual_regions_json",
                "has_formula",
                "formula_count",
                "formula_latex",
                "formula_image_paths",
                "formula_raw_text",
                "split_reason",
                "parser_backend",
                "parse_quality",
                "complexity_score",
                "mineru_cache_key",
                "mineru_used",
                "mineru_error",
                "table_html",
                "table_caption",
                "section_title",
                "chunk_index",
                "physics_hint",
                "api_terms",
                "boundary_terms",
                "expression_terms",
            ],
        },
        "image_handling": {
            "strategy": "render_useful_visual_crops_only",
            "page_image_dir": str(KNOWLEDGE_DB_DIR / "page_images"),
            "formula_image_dir": str(KNOWLEDGE_DB_DIR / "formula_images"),
        },
        "formula_ocr": {
            "mode": COMSOL_RAG_ENABLE_FORMULA_OCR,
            "pix2text_available": deps.get("pix2text", False),
        },
        "pdf_parser": {
            "backend": COMSOL_RAG_PDF_BACKEND,
            "mineru_mode": COMSOL_RAG_MINERU_MODE,
            "mineru_available": mineru.get("available", False),
            "mineru_command": mineru.get("command", ""),
            "mineru_command_path": mineru.get("command_path", ""),
            "mineru_cache_dir": mineru.get("cache_dir", ""),
            "mineru_complexity_threshold": COMSOL_RAG_MINERU_COMPLEXITY_THRESHOLD,
            "mineru_timeout_sec": mineru.get("timeout_sec"),
        },
    }
    if not deps.get("chromadb"):
        result["vector_store"] = {"initialized": False, "count": 0}
        result["status"] = "Dependencies not installed"
        return result
    if not db_file.exists():
        result["vector_store"] = {
            "initialized": False,
            "count": 0,
            "modules": [],
            "module_count": 0,
            "db_exists": False,
        }
        result["status"] = "Knowledge base not built"
        return result
    result["vector_store"] = _read_chroma_stats_without_embeddings()
    if not compatibility["compatible"]:
        result["status"] = "Knowledge base requires rebuild"
    else:
        result["status"] = "Ready" if result["vector_store"].get("count", 0) else "Knowledge base not built"
    return result


def _read_chroma_stats_without_embeddings(db_dir: str | Path = KNOWLEDGE_DB_DIR) -> dict:
    """Read persisted Chroma stats without initializing Chroma embeddings."""
    try:
        db_file = Path(db_dir) / "chroma.sqlite3"
        with sqlite3.connect(str(db_file)) as connection:
            collection = connection.execute("select id from collections where name = ?", (COLLECTION_NAME,)).fetchone()
            if not collection:
                return {
                    "initialized": False,
                    "count": 0,
                    "modules": [],
                    "module_count": 0,
                    "db_exists": True,
                    "error": None,
                    "message": "Collection comsol_docs is not built yet.",
                }

            segment_rows = connection.execute("select id from segments where collection = ?", (collection[0],)).fetchall()
            segment_ids = [row[0] for row in segment_rows]
            if not segment_ids:
                return {
                    "initialized": False,
                    "count": 0,
                    "modules": [],
                    "module_count": 0,
                    "db_exists": True,
                    "error": None,
                    "message": "Collection comsol_docs has no segments.",
                }

            placeholders = ",".join("?" for _ in segment_ids)
            count = connection.execute(
                f"select count(*) from embeddings where segment_id in ({placeholders})",
                segment_ids,
            ).fetchone()[0]
            module_rows = connection.execute(
                f"""
                select distinct m.string_value
                from embedding_metadata m
                join embeddings e on e.id = m.id
                where e.segment_id in ({placeholders})
                  and m.key = 'module'
                  and m.string_value is not null
                order by m.string_value
                """,
                segment_ids,
            ).fetchall()
            modules = [row[0] for row in module_rows if row[0]]
        return {
            "initialized": True,
            "count": count,
            "modules": modules,
            "module_count": len(modules),
            "db_exists": True,
        }
    except Exception as exc:
        message = str(exc)
        missing_collection = "does not exist" in message and "comsol_docs" in message
        return {
            "initialized": False,
            "count": 0,
            "modules": [],
            "module_count": 0,
            "db_exists": True,
            "error": None if missing_collection else message,
            "message": "Collection comsol_docs is not built yet." if missing_collection else message,
        }


def rag_build(rebuild: bool = False, limit: Optional[int] = None, from_package: Optional[str] = None) -> dict:
    deps = check_pdf_dependencies()
    required_ready = deps.get("pymupdf", False) and deps.get("chromadb", False)
    if not required_ready:
        return {"success": False, "error": "Missing RAG dependencies.", "dependencies": deps}
    retriever = get_retriever()
    if from_package:
        stats = retriever.rebuild_from_package(from_package, limit=limit, force_rebuild=rebuild)
    else:
        stats = retriever.rebuild_from_pdfs(limit=limit, force_rebuild=rebuild)
    stats["success"] = True
    if stats.get("status") == "paused":
        stats["success"] = False
    return stats


def rag_search(query: str, n_results: int = DEFAULT_RETURN_K, module: Optional[str] = None) -> dict:
    if not query.strip():
        return {"success": False, "error": "query is empty"}
    status = rag_status()
    if status.get("vector_store", {}).get("count", 0) == 0:
        return {"success": False, "error": "PDF knowledge base not built. Run rag_build(rebuild=True).", "status": status}
    if not status.get("compatibility", {}).get("compatible", True):
        return {"success": False, "error": "PDF knowledge base is incompatible with current embedding configuration. Rebuild it first.", "status": status}
    results = get_retriever().search(query, n_results=n_results, module_filter=module)
    return {
        "success": True,
        "query": query,
        "module_filter": module,
        "results": [result.to_dict() for result in results],
        "count": len(results),
        "fetch_k": RERANK_FETCH_K,
        "rerank_method": RERANK_METHOD,
    }


def rag_list_modules() -> dict:
    modules = PDFProcessor(PDF_DIR).get_available_modules()
    return {"success": True, "modules": modules, "count": len(modules)}


def _paused_build_result(
    reason: str,
    state: dict,
    pdf_files_found: int,
    chunks_generated: int = 0,
    chunks_added: int = 0,
) -> dict:
    return {
        "success": False,
        "status": "paused",
        "pdf_files_found": pdf_files_found,
        "chunks_generated": chunks_generated,
        "chunks_added": chunks_added,
        "error": reason,
        "build_state": state,
        "resume_hint": "Fix the reported issue, then rerun scripts/build_knowledge_base.py without --rebuild to continue from the last successful batch. Use --rebuild only when you intentionally want to start over.",
    }


def _clear_generated_visual_cache(db_dir: str | Path) -> None:
    base = Path(db_dir)
    for child in (base / "page_images", base / "formula_images"):
        try:
            if child.exists():
                shutil.rmtree(child)
        except Exception as exc:
            logger.warning("Unable to clear generated visual cache %s: %s", child, exc)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _search_metadata(meta: dict) -> dict:
    page_image_paths = meta.get("page_image_paths", "")
    image_paths = _metadata_path_list(page_image_paths)
    formula_paths = _metadata_path_list(meta.get("formula_image_paths", ""))
    page = meta.get("page")
    return {
        "doc_id": meta.get("doc_id", ""),
        "title": meta.get("title", meta.get("section_title", "")),
        "section_path": _metadata_json_list(meta.get("section_path", "")),
        "section_path_text": meta.get("section_path_text", ""),
        "section_title": meta.get("section_title", ""),
        "chunk_index": meta.get("chunk_index"),
        "chunk_type": meta.get("chunk_type", "page"),
        "page_start": meta.get("page_start", page),
        "page_end": meta.get("page_end", page),
        "is_cross_page": bool(meta.get("is_cross_page", False)),
        "page_image_paths": image_paths,
        "visual_count": meta.get("visual_count", 0),
        "visual_kinds": meta.get("visual_kinds", ""),
        "visual_regions_json": meta.get("visual_regions_json", ""),
        "has_formula": bool(meta.get("has_formula", False)),
        "formula_count": meta.get("formula_count", 0),
        "formula_latex": meta.get("formula_latex", ""),
        "formula_raw_text": meta.get("formula_raw_text", ""),
        "formula_image_paths": formula_paths,
        "split_reason": meta.get("split_reason", ""),
        "parser_backend": meta.get("parser_backend", ""),
        "parse_quality": meta.get("parse_quality", ""),
        "complexity_score": meta.get("complexity_score", 0),
        "mineru_cache_key": meta.get("mineru_cache_key", ""),
        "mineru_used": bool(meta.get("mineru_used", False)),
        "mineru_error": meta.get("mineru_error", ""),
        "table_html": meta.get("table_html", ""),
        "table_caption": meta.get("table_caption", ""),
        "image_links": _metadata_path_list(meta.get("image_links", "")),
        "table_ids": _metadata_json_list(meta.get("table_ids", "")),
        "formula_ids": _metadata_json_list(meta.get("formula_ids", "")),
        "token_count": meta.get("token_count", 0),
        "package_root": meta.get("package_root", ""),
        "physics_hint": meta.get("physics_hint", ""),
        "api_terms": meta.get("api_terms", ""),
        "boundary_terms": meta.get("boundary_terms", ""),
        "expression_terms": meta.get("expression_terms", ""),
    }


def _metadata_path_list(value) -> list[str]:
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, list):
                return [str(path) for path in parsed if path]
        return [path for path in value.split("|") if path]
    if isinstance(value, list):
        return [str(path) for path in value if path]
    return []


def _metadata_json_list(value) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    if not isinstance(value, str) or not value.strip():
        return []
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return [value]
    if isinstance(parsed, list):
        return [str(item) for item in parsed]
    return [str(parsed)]


def _read_json_file(path: Path) -> dict:
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.warning("Unable to read JSON file %s: %s", path, exc)
    return {}


def _validate_embedding_package(package_root: Path) -> dict:
    if not package_root.exists():
        return {"success": False, "error": f"Package root not found: {package_root}", "chunk_count": 0}
    chunks_path = package_root / "chunks.jsonl"
    if not chunks_path.exists():
        return {"success": False, "error": f"chunks.jsonl not found in package: {package_root}", "chunk_count": 0}
    manifest = _read_json_file(package_root / "manifest.json")
    report = _read_json_file(package_root / "report.json")
    required = {"chunk_id", "embedding_text", "text", "source_pdf", "module", "chunk_type"}
    chunk_count = 0
    try:
        with chunks_path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                chunk = json.loads(line)
                if not isinstance(chunk, dict):
                    return {"success": False, "error": f"Invalid JSON object at chunks.jsonl:{line_number}", "chunk_count": chunk_count}
                missing = sorted(required - set(chunk))
                if missing:
                    return {
                        "success": False,
                        "error": f"Missing required fields at chunks.jsonl:{line_number}: {missing}",
                        "chunk_count": chunk_count,
                    }
                if not str(chunk.get("embedding_text") or "").strip():
                    return {
                        "success": False,
                        "error": f"Empty embedding_text at chunks.jsonl:{line_number}",
                        "chunk_count": chunk_count,
                    }
                chunk_count += 1
    except (OSError, json.JSONDecodeError) as exc:
        return {"success": False, "error": f"Unable to parse chunks.jsonl: {exc}", "chunk_count": chunk_count}
    expected = int(report.get("chunk_count") or manifest.get("counts", {}).get("chunks") or 0)
    if expected and expected != chunk_count:
        return {
            "success": False,
            "error": f"chunks.jsonl count mismatch: expected {expected}, parsed {chunk_count}",
            "chunk_count": chunk_count,
        }
    return {
        "success": True,
        "chunk_count": chunk_count,
        "pdf_count": int(report.get("pdf_count") or report.get("document_count") or 0),
        "manifest": manifest,
        "report": report,
    }


def _iter_package_chunks(chunks_path: Path, limit: Optional[int] = None):
    emitted = 0
    with chunks_path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if limit is not None and emitted >= limit:
                break
            if not line.strip():
                continue
            chunk = json.loads(line)
            if not isinstance(chunk, dict):
                raise ValueError(f"Invalid JSON object at {chunks_path}:{line_number}")
            if not str(chunk.get("embedding_text") or "").strip():
                raise ValueError(f"Empty embedding_text at {chunks_path}:{line_number}")
            emitted += 1
            yield chunk


def _package_chunk_metadata(chunk: dict) -> dict:
    section_path = chunk.get("section_path") if isinstance(chunk.get("section_path"), list) else []
    image_links = chunk.get("image_links") if isinstance(chunk.get("image_links"), list) else []
    table_ids = chunk.get("table_ids") if isinstance(chunk.get("table_ids"), list) else []
    formula_ids = chunk.get("formula_ids") if isinstance(chunk.get("formula_ids"), list) else []
    page_start = _int_or_zero(chunk.get("page_start"))
    page_end = _int_or_zero(chunk.get("page_end")) or page_start
    title = str(chunk.get("title") or "")
    text = str(chunk.get("text") or "")
    metadata = {
        "source": str(chunk.get("source_pdf") or ""),
        "doc_id": str(chunk.get("doc_id") or ""),
        "module": str(chunk.get("module") or ""),
        "chapter": title,
        "title": title,
        "section_title": title,
        "section_path": section_path,
        "section_path_text": " > ".join(str(part) for part in section_path),
        "page": page_start,
        "page_start": page_start,
        "page_end": page_end,
        "chunk_type": str(chunk.get("chunk_type") or ""),
        "chunk_index": _chunk_index_from_id(str(chunk.get("chunk_id") or "")),
        "split_reason": str(chunk.get("split_reason") or ""),
        "image_links": image_links,
        "page_image_paths": "|".join(str(path) for path in image_links),
        "table_ids": table_ids,
        "formula_ids": formula_ids,
        "token_count": _int_or_zero(chunk.get("token_count")),
        "block_start": str(chunk.get("block_start") or ""),
        "block_end": str(chunk.get("block_end") or ""),
        "parser_backend": "rag_embedding_package",
        "parse_quality": "precleaned",
        "is_cross_page": page_end > page_start,
        "visual_count": len(image_links),
        "visual_kinds": _visual_kinds_for_chunk(chunk),
        "visual_regions_json": "",
        "has_formula": bool(formula_ids) or "$$" in text,
        "formula_count": len(formula_ids),
        "formula_latex": text if chunk.get("chunk_type") == "formula_chunk" else "",
        "formula_raw_text": "",
        "formula_image_paths": "",
        "table_html": "",
        "table_caption": "",
        "physics_hint": ",".join(_physics_hints(text, str(chunk.get("module") or ""))),
        "api_terms": ",".join(_extract_terms(text, API_PATTERNS)),
        "boundary_terms": ",".join(_extract_terms(text, BOUNDARY_PATTERNS)),
        "expression_terms": ",".join(_extract_terms(text, EXPRESSION_PATTERNS)),
    }
    return _metadata_safe(metadata)


def _int_or_zero(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _chunk_index_from_id(chunk_id: str) -> int:
    match = re.search(r"__c(\d+)$", chunk_id)
    return int(match.group(1)) if match else 0


def _visual_kinds_for_chunk(chunk: dict) -> str:
    chunk_type = str(chunk.get("chunk_type") or "")
    if chunk_type == "table_chunk":
        return "table"
    if chunk_type == "visual_chunk":
        return "visual"
    if chunk.get("image_links"):
        return "image"
    return ""


def _dedupe_and_diversify(results: list[SearchResult], limit: int) -> list[SearchResult]:
    deduped: list[SearchResult] = []
    seen_texts: set[str] = set()
    seen_location_sections: set[tuple] = set()
    for result in results:
        text_key = _text_fingerprint(result.text)
        if text_key in seen_texts:
            continue
        metadata = result.metadata or {}
        location_key = (
            result.source,
            metadata.get("page_start", result.page),
            metadata.get("page_end", result.page),
            metadata.get("section_title", ""),
        )
        if location_key in seen_location_sections:
            continue
        seen_texts.add(text_key)
        seen_location_sections.add(location_key)
        deduped.append(result)

    selected: list[SearchResult] = []
    location_counts: dict[tuple, int] = {}
    for result in deduped:
        metadata = result.metadata or {}
        location = (result.source, metadata.get("page_start", result.page))
        if location_counts.get(location, 0) >= 2 and len(selected) < limit - 1:
            continue
        selected.append(result)
        location_counts[location] = location_counts.get(location, 0) + 1
        if len(selected) >= limit:
            break
    if len(selected) < limit:
        selected_ids = {id(item) for item in selected}
        for result in deduped:
            if id(result) not in selected_ids:
                selected.append(result)
                if len(selected) >= limit:
                    break
    return selected


def _text_fingerprint(value: str) -> str:
    normalized = re.sub(r"\W+", " ", value or "").lower().strip()
    return normalized[:700]


def heuristic_rerank_score(query: str, text: str, source: str, module: str, retrieval_score: float) -> float:
    """Offline rerank score using retrieval similarity and COMSOL-specific lexical signals."""
    query_terms = _tokenize(query)
    text_terms = _tokenize(text)
    source_terms = _tokenize(source)
    module_terms = _tokenize(module.replace("_", " "))
    if not query_terms:
        return round(retrieval_score, 6)

    text_counter = set(text_terms)
    source_counter = set(source_terms)
    module_counter = set(module_terms)
    overlap = sum(1 for term in query_terms if term in text_counter)
    source_overlap = sum(1 for term in query_terms if term in source_counter)
    module_overlap = sum(1 for term in query_terms if term in module_counter)
    lexical_score = overlap / max(len(set(query_terms)), 1)
    source_score = source_overlap / max(len(set(query_terms)), 1)
    module_score = module_overlap / max(len(set(query_terms)), 1)

    lower_text = text.lower()
    lower_query = query.lower()
    domain_bonus = 0.0
    for term, weight in DOMAIN_TERMS.items():
        if term in lower_query and term in lower_text:
            domain_bonus += weight
        elif term in lower_text and any(piece in lower_query for piece in term.split(".")):
            domain_bonus += weight * 0.35

    score = (0.55 * retrieval_score) + (0.3 * lexical_score) + (0.08 * module_score) + (0.04 * source_score) + domain_bonus
    return round(score, 6)


def _tokenize(value: str) -> list[str]:
    return [token.lower() for token in re.findall(r"[A-Za-z][A-Za-z0-9_.()]*|\d+[A-Za-z0-9_.()]*", value or "")]
