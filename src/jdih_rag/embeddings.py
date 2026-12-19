"""Integrasi Gemini Embedding API menggunakan SDK resmi google-genai."""

from __future__ import annotations

import logging
import math
import time
from typing import Any

logger = logging.getLogger(__name__)


def l2_normalize(vec: list[float]) -> list[float]:
    """Normalisasi L2 agar cosine similarity stabil untuk dimensi fleksibel."""
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return [0.0 for _ in vec]
    return [v / norm for v in vec]


def _is_auth_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "400",
            "401",
            "403",
            "api_key_invalid",
            "api key not valid",
            "unauthenticated",
            "permission_denied",
            "invalid argument",
        )
    )


def _is_transient_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "429",
            "resource_exhausted",
            "rate limit",
            "503",
            "500",
            "unavailable",
            "deadline",
            "timeout",
            "connection",
        )
    )


class GeminiEmbedder:
    """Wrapper embed_content dengan batching, retry, normalisasi L2, dan fallback AQ. Vertex Express."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gemini-embedding-001",
        output_dimensionality: int = 768,
        use_vertexai: bool = False,
        client: Any | None = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.model = model
        self.output_dimensionality = output_dimensionality
        self.use_vertexai = use_vertexai
        self._tried_vertex_fallback = False

        if client is not None:
            self.client = client
        else:
            from google import genai

            if not self.api_key:
                raise ValueError("GEMINI_API_KEY belum diset.")
            if self.use_vertexai:
                self.client = genai.Client(vertexai=True, api_key=self.api_key)
            else:
                self.client = genai.Client(api_key=self.api_key)

    def _sanitize_error(self, exc: Exception) -> str:
        text = str(exc)
        if self.api_key and self.api_key in text:
            text = text.replace(self.api_key, "<REDACTED>")
        return text

    def _embed_batch(self, batch: list[str], task_type: str) -> list[list[float]]:
        from google.genai import types

        config = types.EmbedContentConfig(
            task_type=task_type,
            output_dimensionality=self.output_dimensionality,
        )

        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                response = self.client.models.embed_content(
                    model=self.model,
                    contents=batch,
                    config=config,
                )
                embeddings = getattr(response, "embeddings", None) or []
                return [l2_normalize(list(item.values)) for item in embeddings]
            except Exception as exc:
                last_exc = exc
                # Auto-fallback sekali untuk key AQ. (Vertex AI Express Mode)
                if (
                    not self.use_vertexai
                    and not self._tried_vertex_fallback
                    and self.api_key.startswith("AQ.")
                    and _is_auth_error(exc)
                ):
                    self._tried_vertex_fallback = True
                    logger.warning(
                        "Mencoba mode Vertex AI Express untuk key berawalan AQ. setelah error auth: %s",
                        self._sanitize_error(exc),
                    )
                    try:
                        vertex_client = genai.Client(vertexai=True, api_key=self.api_key)
                        response = vertex_client.models.embed_content(
                            model=self.model,
                            contents=batch,
                            config=config,
                        )
                        self.client = vertex_client
                        self.use_vertexai = True
                        embeddings = getattr(response, "embeddings", None) or []
                        return [l2_normalize(list(item.values)) for item in embeddings]
                    except Exception as vertex_exc:
                        last_exc = vertex_exc
                        raise RuntimeError(
                            f"Gagal embedding Gemini (AI Studio maupun Vertex Express): "
                            f"{self._sanitize_error(vertex_exc)}"
                        ) from None

                if attempt < 2 and _is_transient_error(exc):
                    delay = 1.5 * (2**attempt)
                    logger.warning(
                        "Error sementara saat embedding (%s), coba ulang dalam %.1fs...",
                        self._sanitize_error(exc),
                        delay,
                    )
                    time.sleep(delay)
                    continue
                break

        raise RuntimeError(f"Gagal embedding Gemini: {self._sanitize_error(last_exc)}") from None

    def embed_documents(self, texts: list[str], batch_size: int = 50) -> list[list[float]]:
        if not texts:
            return []
        results: list[list[float]] = []
        for idx in range(0, len(texts), batch_size):
            batch = texts[idx : idx + batch_size]
            results.extend(self._embed_batch(batch, task_type="RETRIEVAL_DOCUMENT"))
        return results

    def embed_query(self, text: str) -> list[float]:
        vectors = self._embed_batch([text], task_type="RETRIEVAL_QUERY")
        if not vectors:
            raise RuntimeError("API embedding tidak mengembalikan vektor untuk kueri.")
        return vectors[0]
