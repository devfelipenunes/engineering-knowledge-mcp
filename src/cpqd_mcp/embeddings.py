from __future__ import annotations

import json
import math
import urllib.error
import urllib.request
from urllib.parse import urlparse


class LocalEmbeddingUnavailable(RuntimeError):
    pass


class OllamaEmbedder:
    """Local-only embedding adapter. Requests are restricted to the configured loopback URL."""

    def __init__(self, base_url: str, model: str, timeout: float = 60.0) -> None:
        parsed = urlparse(base_url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("CPQD_OLLAMA_URL must point to localhost")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _RejectRedirects()
        )

    def _get_json(self, path: str) -> dict:
        request = urllib.request.Request(f"{self.base_url}{path}", method="GET")
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                value = json.loads(response.read())
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise LocalEmbeddingUnavailable(type(exc).__name__) from exc
        if not isinstance(value, dict):
            raise LocalEmbeddingUnavailable("invalid_response")
        return value

    def _post_json(self, path: str, payload: dict) -> dict:
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                value = json.loads(response.read())
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise LocalEmbeddingUnavailable(type(exc).__name__) from exc
        if not isinstance(value, dict):
            raise LocalEmbeddingUnavailable("invalid_response")
        return value

    def model_id(self) -> str:
        response = self._get_json("/api/tags")
        models = response.get("models", [])
        match = next(
            (
                item
                for item in models
                if isinstance(item, dict)
                and item.get("name") == self.model
                and isinstance(item.get("digest"), str)
            ),
            None,
        )
        if match is None:
            raise LocalEmbeddingUnavailable("model_not_installed")
        return f"{self.model}@{match['digest']}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        response = self._post_json("/api/embed", {"model": self.model, "input": texts})
        vectors = response.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise LocalEmbeddingUnavailable("invalid_vector_batch")
        cleaned: list[list[float]] = []
        dimensions = None
        for vector in vectors:
            if not isinstance(vector, list) or not vector:
                raise LocalEmbeddingUnavailable("empty_vector")
            try:
                values = [float(value) for value in vector]
            except (TypeError, ValueError) as exc:
                raise LocalEmbeddingUnavailable("invalid_vector_value") from exc
            if dimensions is None:
                dimensions = len(values)
            if len(values) != dimensions or not all(math.isfinite(value) for value in values):
                raise LocalEmbeddingUnavailable("inconsistent_vector_dimensions")
            cleaned.append(values)
        return cleaned


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None
