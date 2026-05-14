"""DashScope embedding support for COMSOL PDF RAG."""

from __future__ import annotations

import inspect
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Iterable

from ..config import (
    DASHSCOPE_API_KEY,
    EMBEDDING_BATCH_SIZE,
    EMBEDDING_DIMENSION,
    EMBEDDING_ENDPOINT,
    EMBEDDING_MODEL,
    EMBEDDING_RETRY_COUNT,
    EMBEDDING_TIMEOUT_SEC,
)


VALID_DASHSCOPE_DIMENSIONS = {64, 128, 256, 512, 768, 1024, 1536, 2048}
MAX_DASHSCOPE_BATCH_SIZE = 10


class EmbeddingConfigurationError(RuntimeError):
    """Raised when embedding configuration is missing or invalid."""


class EmbeddingServiceError(RuntimeError):
    """Raised when the remote embedding service cannot complete a request."""


@dataclass(frozen=True)
class DashScopeEmbeddingConfig:
    api_key: str
    endpoint: str = EMBEDDING_ENDPOINT
    model: str = EMBEDDING_MODEL
    dimension: int = EMBEDDING_DIMENSION
    timeout_sec: float = EMBEDDING_TIMEOUT_SEC
    batch_size: int = EMBEDDING_BATCH_SIZE
    retry_count: int = EMBEDDING_RETRY_COUNT

    def validate(self) -> None:
        if not self.api_key.strip():
            raise EmbeddingConfigurationError(
                "DASHSCOPE_API_KEY is not configured. Put it in env.local, then rerun the RAG build."
            )
        if self.model != "text-embedding-v4":
            raise EmbeddingConfigurationError(
                f"Unsupported embedding model {self.model!r}. This project uses DashScope text-embedding-v4 only."
            )
        if self.dimension not in VALID_DASHSCOPE_DIMENSIONS:
            raise EmbeddingConfigurationError(
                f"Unsupported embedding dimension {self.dimension}. Use one of {sorted(VALID_DASHSCOPE_DIMENSIONS)}."
            )
        if self.batch_size < 1 or self.batch_size > MAX_DASHSCOPE_BATCH_SIZE:
            raise EmbeddingConfigurationError(
                f"COMSOL_AGENT_EMBEDDING_BATCH_SIZE must be between 1 and {MAX_DASHSCOPE_BATCH_SIZE}."
            )

    def public_dict(self) -> dict:
        return {
            "provider": "dashscope",
            "model": self.model,
            "dimension": self.dimension,
            "endpoint": self.endpoint,
            "batch_size": self.batch_size,
            "timeout_sec": self.timeout_sec,
            "retry_count": self.retry_count,
            "api_key_configured": bool(self.api_key.strip()),
        }


def get_embedding_config(validate: bool = False) -> DashScopeEmbeddingConfig:
    config = DashScopeEmbeddingConfig(api_key=DASHSCOPE_API_KEY)
    if validate:
        config.validate()
    return config


class DashScopeEmbeddingFunction:
    """Chroma-compatible embedding function backed by DashScope REST."""

    __call__ = None

    def __init__(self, config: DashScopeEmbeddingConfig | None = None):
        self.config = config or get_embedding_config(validate=True)
        self.config.validate()

    def _call(self, input):  # Chroma validates that this parameter is named "input".
        return self.embed(input)

    def embed_query(self, input):
        return self.embed(input)

    @staticmethod
    def name() -> str:
        return "dashscope_text_embedding_v4"

    def get_config(self) -> dict:
        public = self.config.public_dict()
        public.pop("api_key_configured", None)
        return public

    def is_legacy(self) -> bool:
        return False

    def default_space(self) -> str:
        return "cosine"

    def supported_spaces(self) -> list[str]:
        return ["cosine", "l2", "ip"]

    @staticmethod
    def build_from_config(config: dict) -> "DashScopeEmbeddingFunction":
        return DashScopeEmbeddingFunction(
            DashScopeEmbeddingConfig(
                api_key=DASHSCOPE_API_KEY,
                endpoint=str(config.get("endpoint", EMBEDDING_ENDPOINT)),
                model=str(config.get("model", EMBEDDING_MODEL)),
                dimension=int(config.get("dimension", EMBEDDING_DIMENSION)),
                timeout_sec=float(config.get("timeout_sec", EMBEDDING_TIMEOUT_SEC)),
                batch_size=int(config.get("batch_size", EMBEDDING_BATCH_SIZE)),
                retry_count=int(config.get("retry_count", EMBEDDING_RETRY_COUNT)),
            )
        )

    def embed(self, texts: str | Iterable[str]) -> list[list[float]]:
        if isinstance(texts, str):
            normalized = [texts]
        else:
            normalized = [str(text) for text in texts]
        if not normalized:
            return []

        embeddings: list[list[float]] = []
        batch_size = min(self.config.batch_size, MAX_DASHSCOPE_BATCH_SIZE)
        for start in range(0, len(normalized), batch_size):
            embeddings.extend(self._embed_batch(normalized[start : start + batch_size]))
        return embeddings

    def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        payload = {
            "model": self.config.model,
            "input": texts,
            "dimensions": self.config.dimension,
            "encoding_format": "float",
        }
        data = json.dumps(payload).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        request = urllib.request.Request(self.config.endpoint, data=data, headers=headers, method="POST")

        last_error: Exception | None = None
        for attempt in range(self.config.retry_count + 1):
            try:
                with urllib.request.urlopen(request, timeout=self.config.timeout_sec) as response:
                    body = response.read().decode("utf-8")
                return self._parse_embeddings(body, len(texts))
            except urllib.error.HTTPError as exc:
                message = _read_http_error(exc)
                if exc.code in {400, 401, 403}:
                    raise EmbeddingServiceError(f"DashScope embedding request failed with HTTP {exc.code}: {message}") from exc
                last_error = EmbeddingServiceError(f"DashScope embedding request failed with HTTP {exc.code}: {message}")
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
                last_error = exc
            if attempt < self.config.retry_count:
                time.sleep(min(2**attempt, 8))

        raise EmbeddingServiceError(f"DashScope embedding request failed after retries: {last_error}") from last_error

    def _parse_embeddings(self, body: str, expected_count: int) -> list[list[float]]:
        parsed = json.loads(body)
        data = parsed.get("data")
        if not isinstance(data, list) or len(data) != expected_count:
            raise EmbeddingServiceError(
                f"DashScope returned {len(data) if isinstance(data, list) else 'invalid'} embeddings; expected {expected_count}."
            )
        ordered = sorted(data, key=lambda item: int(item.get("index", 0)))
        embeddings = [item.get("embedding") for item in ordered]
        for embedding in embeddings:
            if not isinstance(embedding, list) or len(embedding) != self.config.dimension:
                actual = len(embedding) if isinstance(embedding, list) else "invalid"
                raise EmbeddingServiceError(
                    f"DashScope returned embedding dimension {actual}; expected {self.config.dimension}."
                )
        return embeddings


def _read_http_error(exc: urllib.error.HTTPError) -> str:
    try:
        return exc.read().decode("utf-8", errors="replace")
    except Exception:
        return str(exc)


DashScopeEmbeddingFunction.__call__ = DashScopeEmbeddingFunction._call
DashScopeEmbeddingFunction.__signature__ = inspect.signature(DashScopeEmbeddingFunction._call)
